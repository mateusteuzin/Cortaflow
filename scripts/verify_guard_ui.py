"""Browser checks with synthetic account data. All API requests stay in the fixture."""
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect
from app.services.access_guard import prepare, Password
from unittest.mock import patch

STATIC = Path(__file__).resolve().parents[1] / "app/static"


def run(browser, width, live=False):
    origin = "https://cortaflow.com.br" if live else "https://guard.test"
    page = browser.new_page(viewport={"width": width, "height": 840}, service_workers="block",
                            is_mobile=width<600, has_touch=width<600)
    page.set_default_timeout(12000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    user = dict(id=1, nome="Teste", email="teste@example.org", auth_version=1, perfil="administrador",
                two_factor_enabled=False, assinatura={"active":True,"plan":"premium","features":[]})
    with patch("app.services.access_guard.check_password"), patch("app.services.access_guard.one",return_value=None):
        setup = prepare(Password(senha="example"),user)
    answers = {
        "/api/auth/login": {"two_factor_required":True,"challenge":"example"},
        "/api/auth/2fa/verificar": {"access_token":"local-test","nome":"Teste"},
        "/api/auth/2fa/preparar": setup,
        "/api/auth/2fa/ativar": {"access_token":"local-next","codes":["A"*16]*8},
        "/api/auth/2fa/desativar": {"access_token":"local-off"},
        "/api/painel/contexto":user,
        "/api/painel/resumo":{"total":0,"cortes":0,"agendamentos":[],"estoque":[],"fidelidade":[]},
        "/api/barbearia/perfil":{"nome":"Teste","slug":"teste"},
        "/api/push/config":{"enabled":False},
    }
    def handle(route):
        req = route.request
        path = urlsplit(req.url).path
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if path.startswith("/api/"):
            if req.method != "GET" and path not in answers:
                errors.append(path)
                return route.abort()
            return route.fulfill(json=answers.get(path,[]))
        if req.method != "GET":
            return route.abort()
        if live:
            return route.continue_()
        file = STATIC / ({"/":"landing.html","/painel":"index.html"}.get(path) or path.lstrip("/"))
        return route.fulfill(path=file) if file.is_file() else route.abort()
    page.route("**/*",handle)
    page.goto(origin + "/",wait_until="domcontentloaded")
    page.locator(".footer-access button").click()
    page.fill("#email",user["email"])
    page.fill("#password","synthetic-setup-01")
    page.click("#login-form [type=submit]")
    dlg = page.locator("dialog.cf-guard")
    submit = dlg.locator("[type=submit]")
    def enter_code():
        dlg.locator("[name=code]").fill("123456")
        submit.click()
    expect(dlg).to_be_visible()
    assert not page.evaluate("localStorage.getItem('token')")
    enter_code()
    page.wait_for_url(origin+"/painel")
    if width<821:
        page.click("#menu")
    page.locator('nav [data-view="conta"]').first.click()
    manage = page.locator("#cf-security-manage")
    manage.click()
    dlg.locator("[name=senha]").fill("synthetic-setup-01")
    submit.click()
    expect(dlg.locator("img")).to_be_visible()
    dlg.locator("img").evaluate("img=>img.decode()")
    assert dlg.evaluate("d=>d.scrollWidth<=d.clientWidth+1")
    enter_code()
    expect(dlg.locator("pre")).to_be_visible()
    dlg.locator("[type=checkbox]").check()
    submit.click()
    expect(manage).to_have_text("Desativar")
    manage.click()
    dlg.locator("[name=senha]").fill("synthetic-setup-01")
    enter_code()
    expect(manage).to_have_text("Ativar proteção")
    assert not errors,errors
    page.close()
    print("PASS",width,flush=True)


if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge",headless=True)
        for width in (390,1440):
            run(browser,width)
        browser.close()
