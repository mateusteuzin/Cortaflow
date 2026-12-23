"""Local Stripe contract checks. All network and database writes are replaced."""
import asyncio
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
import stripe
from fastapi import HTTPException

from app import main


@pytest.fixture
def billing(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_" + "x" * 30)
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_local_fixture_only")
    monkeypatch.setattr(stripe, "api_key", None)
    monkeypatch.setattr(main, "one", Mock(return_value={
        "id": 3, "nome": "Teste", "stripe_customer_id": "cus_simulado",
        "stripe_subscription_id": None, "plano_ativo": False,
    }))
    session = SimpleNamespace(id="cs_test_mock", url="https://checkout.stripe.com/c/pay/cs_test_mock")
    create = Mock(return_value=session)
    monkeypatch.setattr(stripe.checkout.Session, "create", create)
    return create


@pytest.mark.parametrize("plan,amount", [("essencial", 2990), ("profissional", 4490), ("premium", 6490)])
@pytest.mark.parametrize("pending", [True, False])
def test_subscription_checkout(billing, plan, amount, pending):
    request = SimpleNamespace(base_url="https://example.test/")
    email = "cliente@example.test"
    if pending:
        result = main._create_pending_checkout(
            {"id": 3, "plano": plan, "email": email, "checkout_idempotency_key": "fixture"}, request)
        assert result.url == billing.return_value.url
        assert billing.call_args.kwargs["idempotency_key"] == "pending-checkout-3-fixture"
    else:
        result = main.create_checkout(main.CheckoutRequest(plan=plan), request,
                                      {"barbearia_id": 3, "id": 42, "email": email})
        assert result["url"] == billing.return_value.url
    billing.assert_called_once()
    params = billing.call_args.kwargs
    assert params["mode"] == "subscription"
    assert params["payment_method_collection"] == "if_required"
    assert params["metadata"]["plan"] == plan
    line, = params["line_items"]
    assert line["quantity"] == 1
    price = line["price_data"]
    assert price["unit_amount"] == amount and price["currency"] == "brl"
    assert price["recurring"] == {"interval": "month"}
    sub = params["subscription_data"]
    assert sub["trial_period_days"] == 14
    assert sub["trial_settings"]["end_behavior"]["missing_payment_method"] == "cancel"
    origin = "https://example.test/" + ("" if pending else "painel")
    assert params["success_url"] == origin + "?checkout=sucesso&session_id={CHECKOUT_SESSION_ID}"
    assert params["cancel_url"] == origin + "?checkout=cancelado"


def test_signed_stripe_event_and_redelivery(billing, monkeypatch):
    claim = Mock(side_effect=[True, False])
    process, finish = Mock(), Mock()
    monkeypatch.setattr(main, "_claim_stripe_event", claim)
    monkeypatch.setattr(main, "_process_stripe_event", process)
    monkeypatch.setattr(main, "_finish_stripe_event", finish)
    body = json.dumps({"id": "evt_test_local", "object": "event", "type": "checkout.session.completed",
                       "data": {"object": {"id": "cs_test_mock", "object": "checkout.session"}}})
    ts = int(time.time())
    signature = hmac.new(b"whsec_local_fixture_only", f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
    request = SimpleNamespace(body=AsyncMock(return_value=body.encode()),
                              headers={"stripe-signature": f"t={ts},v1={signature}"})
    assert asyncio.run(main.stripe_webhook(request)) == {"received": True}
    assert asyncio.run(main.stripe_webhook(request)) == {"received": True, "duplicate": True}
    request.body.return_value = (body + " ").encode()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.stripe_webhook(request))
    assert exc.value.status_code == 400
    assert claim.call_count == 2
    process.assert_called_once()
    finish.assert_called_once_with("evt_test_local")


def test_expired_owner_can_access_billing_but_not_the_business_panel(monkeypatch):
    from app import security
    owner = {"perfil": "administrador", "plano_ativo": False}
    monkeypatch.setattr(security, "_authenticated_user", lambda auth: owner)
    assert main.billing_owner(owner) is owner
    with pytest.raises(HTTPException) as inactive:
        security.current_user(None)
    assert inactive.value.status_code == 402
    with pytest.raises(HTTPException) as staff:
        main.billing_owner({"perfil": "barbeiro", "plano_ativo": True})
    assert staff.value.status_code == 403


@pytest.mark.parametrize("status,reactivate,expected", [
    ("canceled", False, 402), ("past_due", True, 402), ("trialing", True, 409),
    ("active", True, 409), ("canceled", True, 200),
])
def test_reactivation_is_explicit_and_does_not_restart_trial(billing, status, reactivate, expected):
    main.one.return_value.update(stripe_subscription_id="sub_old", subscription_status=status,
                                 plano_ativo=status in {"active", "trialing"})
    args = (main.CheckoutRequest(plan="profissional", reactivate=reactivate),
            SimpleNamespace(base_url="https://example.test/"), {"barbearia_id": 3, "id": 42})
    if expected != 200:
        with pytest.raises(HTTPException) as exc:
            main.create_checkout(*args)
        assert exc.value.status_code == expected
        billing.assert_not_called()
        return
    assert main.create_checkout(*args)["url"] == billing.return_value.url
    params = billing.call_args.kwargs
    assert "trial_period_days" not in params["subscription_data"]
    assert params["customer"] == "cus_simulado"
    assert params["line_items"][0]["price_data"]["unit_amount"] == 4490


def test_subscription_period_advances_after_trial():
    subscription = {"trial_end": 10, "status": "trialing",
                    "items": {"data": [{"current_period_end": 30}]}}
    assert main._subscription_period_end_value(subscription) == 10
    subscription["status"] = "active"
    assert main._subscription_period_end_value(subscription) == 30
    subscription.pop("items")
    assert main._subscription_period_end_value(subscription) is None
    subscription["current_period_end"] = 40
    assert main._subscription_period_end_value(subscription) == 40


@pytest.mark.parametrize("event,status", [
    ("invoice.payment_failed", "past_due"),
    ("invoice.payment_succeeded", "active"),
    ("invoice.paid", "active"),
])
@pytest.mark.parametrize("legacy", [True, False])
def test_renewal_uses_exact_subscription_and_current_cycle(billing, event, status, legacy):
    provider = Mock()
    provider.Subscription.retrieve.return_value = {
        "id": "sub_linked", "trial_end": 10, "status": status,
        "items": {"data": [{"quantity": 1, "current_period_end": 50,
                            "price": {"currency": "brl", "unit_amount": 2990,
                                      "recurring": {"interval": "month", "interval_count": 1}}}]},
    }
    invoice = {"subscription": "sub_linked"} if legacy else {
        "parent": {"type": "subscription_details", "subscription_details": {"subscription": "sub_linked"}}}
    main._process_stripe_event(provider, event, invoice)
    provider.Subscription.retrieve.assert_called_once_with("sub_linked")
    assert main.one.call_args_list[0].args[1] == ("sub_linked",)
    updated = main.one.call_args.args[1]
    assert updated[:5] == (status == "active", "essencial", status, "sub_linked", main._timestamp(50))


def test_one_off_or_old_invoice_never_disables_shop(billing):
    provider = Mock()
    main._process_stripe_event(provider, "invoice.payment_failed", {"customer": "cus_simulado"})
    main.one.assert_not_called()
    main.one.return_value = None
    main._process_stripe_event(provider, "invoice.payment_failed", {"subscription": "sub_old"})
    main.one.assert_called_once()
    assert main.one.call_args.args[0].strip().startswith("SELECT")
    provider.Subscription.retrieve.assert_not_called()


def test_portal_is_bound_to_owners_customer_and_returns_to_panel(billing, monkeypatch):
    session = Mock(return_value=SimpleNamespace(url="https://example.test/session"))
    monkeypatch.setattr(stripe.billing_portal.Session, "create", session)
    result = main.billing_portal(SimpleNamespace(base_url="https://example.test/"), {"barbearia_id": 3})
    session.assert_called_once_with(customer="cus_simulado", return_url="https://example.test/painel")
    assert result == {"url": "https://example.test/session"}
    main.one.return_value["stripe_customer_id"] = None
    with pytest.raises(HTTPException) as missing:
        main.billing_portal(SimpleNamespace(), {"barbearia_id": 3})
    assert missing.value.status_code == 422
    session.assert_called_once()


def test_card_flow_returns_to_panel_without_checkout(billing, monkeypatch):
    session = Mock(return_value=SimpleNamespace(url="https://example.test/card"))
    monkeypatch.setattr(stripe.billing_portal.Session, "create", session)
    main.billing_portal(SimpleNamespace(), {"barbearia_id": 3}, update_card=True)
    session.assert_called_once_with(customer="cus_simulado", return_url="https://example.test/painel",
        flow_data={"type": "payment_method_update", "after_completion": {
            "type": "redirect", "redirect": {"return_url": "https://example.test/painel"}}})
    billing.assert_not_called()


@pytest.mark.parametrize("hours,scenario,expected", [
    (73, "missing", False), (72, "missing", True), (1, "missing", True), (-1, "missing", False),
    (24, "customer_card", False), (24, "subscription_card", False), (24, "cancel", False),
    (24, "other_customer", False), (24, "active", False), (24, "expired", False),
])
def test_trial_notice_only_for_unfunded_owner_trial(billing, monkeypatch, hours, scenario, expected):
    end = datetime.now(timezone.utc) + timedelta(hours=hours)
    main.one.return_value.update(stripe_subscription_id="sub_test", subscription_current_period_end=end)
    sub = stripe.Subscription.construct_from({
        "status": "active" if scenario == "active" else "trialing",
        "trial_end": 1 if scenario == "expired" else int(end.timestamp()),
        "cancel_at_period_end": scenario == "cancel",
        "default_payment_method": "pm_test" if scenario == "subscription_card" else None,
        "customer": {"object": "customer", "id": "cus_other" if scenario == "other_customer" else "cus_simulado",
                     "invoice_settings": {"default_payment_method": "pm_test" if scenario == "customer_card" else None}}
    }, None)
    retrieve = Mock(return_value=sub)
    monkeypatch.setattr(stripe.Subscription, "retrieve", retrieve)
    assert main.trial_reminder({"barbearia_id": 3}) == {"show": expected}
    if 0 < hours <= 72:
        retrieve.assert_called_once_with("sub_test", expand=["customer"])
    else:
        retrieve.assert_not_called()
    billing.assert_not_called()
