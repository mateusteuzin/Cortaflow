"""Exercise the panel with synthetic owner data. Never forward API or Stripe requests."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app/static"
OUTPUT = ROOT / "artifacts"


def verify(browser, live, width):
    origin = "https://cortaflow.com.br" if live else "https://panel.test"
    page = browser.new_page(viewport={"width": width, "height": 850}, service_workers="block")
    page.set_default_timeout(8000)
    page.add_init_script("""if (!sessionStorage.getItem('initialized')) {
      sessionStorage.setItem('initialized','1');
      localStorage.setItem('token','synthetic-test');
      localStorage.setItem('cortaflow-theme','light');
    }""")
    errors, requests = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    plan = {"active": True, "status": "trialing", "managed_by_stripe": True, "plan": "premium",
            "current_period_end": (datetime.now(timezone.utc) + timedelta(hours=71)).isoformat()}
    context = {"perfil": "administrador", "nome": "Teste", "assinatura": plan}
    responses = {
        "/api/painel/contexto": context,
        "/api/auth/login": {"access_token": "synthetic-test", "nome": "Teste", "perfil": "administrador"},
        "/api/painel/resumo": {"total": 0, "cortes": 0, "agendamentos": [], "estoque": [], "fidelidade": []},
        "/api/barbearia/perfil": {"nome": "Estúdio", "slug": "studio"},
        "/api/push/config": {"enabled": False},
        "/api/billing/trial-reminder": {"show": True},
        "/api/billing/portal": {"url": "https://stripe.test/card"},
    }

    def route_request(route):
        request = route.request
        url = urlparse(request.url)
        if request.url == "https://stripe.test/card":
            return route.fulfill(body="Simulação", content_type="text/html")
        if not request.url.startswith(origin + "/"):
            return route.abort()
        if url.path.startswith("/api/"):
            if url.path.startswith("/api/billing/") or request.method != "GET":
                requests.append((request.method, url.path, url.query))
            return route.fulfill(json=responses.get(url.path, []))
        if request.method != "GET" or request.headers.get("authorization"):
            return route.abort()
        if live:
            return route.continue_()
        file = STATIC / {"/painel": "index.html", "/": "landing.html"}.get(url.path, url.path.lstrip("/"))
        return route.fulfill(path=file) if file.is_file() else route.abort()

    page.route("**/*", route_request)
    page.goto(origin + "/painel")
    notice = page.locator("#trial-reminder")
    notice.wait_for()
    assert "3 dias" in notice.inner_text()
    assert notice.bounding_box()["x"] >= 0
    assert notice.evaluate("el => el.getBoundingClientRect().right <= innerWidth && el.scrollWidth <= el.clientWidth")
    assert page.locator("#trial-add-card").bounding_box()["height"] >= 44
    page.wait_for_function("document.querySelector('#admin-shop-name')?.textContent === 'Estúdio' || document.body.innerText.includes('Estúdio')")
    page.evaluate("document.fonts.ready")
    page.wait_for_timeout(400)
    page.screenshot(path=OUTPUT / f"trial-{width}.png")
    page.locator("#theme-toggle").click()
    page.wait_for_timeout(300)
    page.screenshot(path=OUTPUT / f"trial-dark-{width}.png")
    for patch in [{"status": "active"}, {"cancel_at_period_end": True}, {"managed_by_stripe": False},
                  {"active": False}, {"current_period_end": "bad"}, {"current_period_end": "2000-01-01"},
                  {"current_period_end": (datetime.now(timezone.utc) + timedelta(hours=73)).isoformat()}]:
        page.evaluate("patch => refreshTrialReminder({...subscription,...patch})", patch)
        assert not notice.is_visible()
    page.evaluate("async () => {sessionContext.perfil='barbeiro'; await refreshTrialReminder(subscription); sessionContext.perfil='administrador'}")
    assert not notice.is_visible()
    assert requests == [("GET", "/api/billing/trial-reminder", "")], requests
    responses["/api/billing/trial-reminder"]["show"] = False
    page.evaluate("refreshTrialReminder(subscription)")
    assert not notice.is_visible()
    responses["/api/billing/trial-reminder"]["show"] = True
    page.evaluate("refreshTrialReminder({...subscription,current_period_end:new Date(Date.now()+72000000).toISOString()})")
    assert "20 horas" in notice.inner_text()
    page.locator("#trial-add-card").click()
    page.wait_for_url("https://stripe.test/card")
    assert [r for r in requests if r[0] != "GET"] == [("POST", "/api/billing/portal", "update_card=true")]
    # The email link keeps its intent through login, but must never start a checkout.
    for signed_in in (True, False):
        page.goto(origin + "/painel")
        notice.wait_for()
        if not signed_in:
            page.evaluate("localStorage.removeItem('token')")
        requests.clear()
        page.goto(origin + "/painel?acao=cadastrar-cartao", wait_until="commit")
        if not signed_in:
            # Wait for the landing modal, not the transient form in the panel shell.
            login = page.locator("#auth-modal #login-form")
            login.locator("#email").fill("owner@example.test")
            login.locator("#password").fill("synthetic-only")
            assert not requests
            login.locator('[type="submit"]').click()
        page.wait_for_url("https://stripe.test/card")
        expected = [] if signed_in else [("POST", "/api/auth/login", "")]
        assert requests == expected + [("POST", "/api/billing/portal", "update_card=true")], requests
    assert not errors, errors
    page.close()
    print(f"PASS {origin} {width}px, simulated Stripe")


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        for width in (360, 390, 768, 1024, 1440, 1920):
            verify(browser, "--production" in sys.argv, width)
        browser.close()
