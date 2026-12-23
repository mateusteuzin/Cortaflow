"""No access to a real database, Stripe account or mail provider."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app import main
from app.services import email


NOW = datetime(2026, 12, 30, 12, 45, tzinfo=timezone.utc)
SHOP = {"owner_name": "<Teste>", "email": "owner@example.test", "shop_name": "Teste & Filhos",
        "stripe_customer_id": "cus_test", "stripe_subscription_id": "sub_test"}


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "synthetic")
    monkeypatch.setenv("RESEND_API_KEY", "synthetic")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test")
    monkeypatch.setattr(main, "all_rows", Mock(return_value=[SHOP]))
    stripe = Mock()
    monkeypatch.setattr(main, "_stripe_client", lambda: stripe)
    monkeypatch.setattr(email, "urlopen", MagicMock())
    return stripe.Subscription.retrieve


@pytest.mark.parametrize("secret,header", [("", "Bearer "), ("synthetic", ""), ("synthetic", "Bearer wrong")])
def test_cron_requires_secret(isolated, monkeypatch, secret, header):
    monkeypatch.setenv("CRON_SECRET", secret)
    with pytest.raises(HTTPException) as error:
        main.process_trial_emails(SimpleNamespace(headers={"authorization": header}))
    assert error.value.status_code == 401
    main.all_rows.assert_not_called()
    email.urlopen.assert_not_called()


def trial(end, **changes):
    return {"customer": {"id": "cus_test"}, "status": "trialing", "trial_end": int(end.timestamp()), **changes}


def test_calendar_days_and_repeat_delivery_keys(isolated):
    # January 2nd in Brasília, January 3rd in UTC. The same trial qualifies twice.
    end = datetime(2027, 1, 3, 2, 59, tzinfo=timezone.utc)
    isolated.return_value = trial(end)
    keys = []
    for offset, subject in [(0, "em 3 dias"), (2, "amanhã")]:
        now = NOW + timedelta(days=offset)
        for minute in (0, 10):
            assert main._process_trial_emails(now + timedelta(minutes=minute)) == {
                "sent": 1, "failed": 0, "skipped": 0}
        sql, bounds = main.all_rows.call_args.args
        assert "u.id=b.usuario_id" in sql and "u.email_verificado" in sql
        assert "NOT b.subscription_cancel_at_period_end" in sql
        assert [b.astimezone(timezone.utc).hour for b in bounds] == [3]*4
        assert [b.date() for b in bounds] == [now.date() + timedelta(days=i) for i in (1,2,3,4)]
        a, b = [call.args[0] for call in email.urlopen.call_args_list[-2:]]
        assert a.data == b.data
        key = a.get_header("Idempotency-key")
        assert key and key == b.get_header("Idempotency-key") and key not in keys
        keys.append(key)
        payload = json.loads(a.data)
        assert payload["to"] == ["owner@example.test"]
        assert subject in payload["subject"]
        assert "&lt;Teste&gt;" in payload["html"] and "Teste &amp; Filhos" in payload["html"]
        for body in (payload["html"], payload["text"]):
            assert "02/01/2027 às 23:59" in body and "Cadastrar cartão" in body
            assert "https://example.test/painel?acao=cadastrar-cartao" in body
            assert "cus_test" not in body and "sub_test" not in body


@pytest.mark.parametrize("changes", [
    {"default_payment_method": "pm_test"}, {"cancel_at_period_end": True},
    {"customer": {"id": "cus_test", "invoice_settings": {"default_payment_method": "pm_test"}}},
    {"customer": {"id": "cus_other"}}, {"status": "active"}, {"status": "canceled"},
    {"trial_end": int((NOW + timedelta(days=2)).timestamp())}, {"trial_end": 1},
])
def test_skip_ineligible_trial(isolated, changes):
    isolated.return_value = trial(NOW + timedelta(days=1), **changes)
    assert main._process_trial_emails(NOW)["skipped"] == 1
    email.urlopen.assert_not_called()


def test_failure_isolated_and_reported(isolated, monkeypatch):
    main.all_rows.return_value = [SHOP, SHOP]
    isolated.side_effect = [RuntimeError("unavailable"), trial(NOW + timedelta(days=1))]
    assert main._process_trial_emails(NOW) == {"failed": 1, "sent": 1, "skipped": 0}
    email.urlopen.assert_called_once()
    monkeypatch.setattr(main, "_process_trial_emails", lambda now: {"failed": 1})
    response = main.process_trial_emails(SimpleNamespace(headers={"authorization": "Bearer synthetic"}))
    assert response.status_code == 502
    assert "no-store" in response.headers["Cache-Control"]
