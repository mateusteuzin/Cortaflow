"""Run python -m scripts.verify_appearance. All requests are served by local fixtures."""
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
OUT = ROOT / "artifacts" / "appearance"
BASE = "https://cortaflow.test"


def verify(browser, width, height):
    shop = {"nome": "BlackBarber", "slug": "blackbarber", "endereco": "R. Vicente Monteiro, 98 · Itarema, CE",
            "booking_mode": "light", "booking_theme": "fluxo", "telefone": "11999999999", "logo_url": ""}
    services = [(1, "Corte degradê", "degrade", 30), (2, "Corte + barba", "combo", 50),
                (3, "Corte social", "social", 25), (4, "Sobrancelha", "sobrancelha", 10)]
    writes, errors = [], []

    def respond(route):
        req = route.request
        url = urlparse(req.url)
        if url.hostname != "cortaflow.test":
            return route.abort()
        path = url.path
        if not path.startswith("/api/"):
            path = {"/painel": "index.html", "/agendar/blackbarber": "cliente.html"}.get(path, path.lstrip("/"))
            file = (STATIC / path).resolve()
            if file.is_relative_to(STATIC) and file.is_file():
                return route.fulfill(path=str(file))
            return route.fulfill(status=404)
        result = []
        if path == "/api/painel/contexto":
            result = {"perfil": "administrador", "nome": "Teste", "barbearia_id": 1,
                      "assinatura": {"active": True, "plan": "premium", "features": ["financeiro", "relatorios"]}}
        elif path == "/api/painel/resumo":
            result = {"total": 155, "cortes": 4, "agendamentos": [], "estoque": [], "fidelidade": []}
        elif path in ("/api/barbearia/perfil", "/api/public/barbearias/blackbarber"):
            result = shop
        elif path.endswith("/servicos"):
            result = [dict(id=i, nome=n, imagem_url=f"/assets/service-{pic}.webp", preco=price,
                           duracao_minutos=40, ativo=True) for i, n, pic, price in services]
        elif path.endswith(("/profissionais", "/barbeiros")):
            result = [{"id": 1, "nome": "Emanuel", "ativo": True}, {"id": 2, "nome": "Léo", "ativo": True}]
        elif path == "/api/barbearia/aparencia":
            assert req.method == "PUT"
            result = req.post_data_json
            assert set(result) == {"booking_theme", "booking_mode"}
            writes.append(result)
            shop.update(result)
        elif path == "/api/push/config":
            result = {"enabled": False}
        return route.fulfill(json=result)

    ctx = browser.new_context(viewport={"width": width, "height": height}, service_workers="block",
                              color_scheme="light", reduced_motion="reduce")
    ctx.route("**/*", respond)
    ctx.on("weberror", lambda error: errors.append(error.error))
    ctx.set_default_timeout(6000)
    admin = ctx.new_page()
    admin.add_init_script("localStorage.setItem('token','synthetic-test')")
    admin.goto(BASE + "/painel")
    if width <= 820:
        admin.click("#menu")
    admin.click('[data-view="aparencia"]')
    admin.wait_for_selector("#theme-fields:enabled")
    assert admin.locator("#save-appearance").is_disabled()
    assert admin.locator("#palettes button").count() == 8
    for name in ["jade", "noite", "iris", "rosa", "terra", "ambar", "lima", "fluxo"]:
        admin.click(f'[data-palette="{name}"]')
        assert admin.locator(f'[data-palette="{name}"]').get_attribute("aria-pressed") == "true"
    assert not writes
    admin.evaluate("scrollTo(0,0)")
    admin.screenshot(path=OUT / f"editor-{width}.png", full_page=True, animations="disabled")
    for name, mode in [("fluxo", "dark"), ("ambar", "dark"), ("#ffffff", "light"), ("#000000", "auto"), ("fluxo", "light")]:
        if name.startswith("#"):
            admin.locator("#custom-color").evaluate("(e,c)=>{e.value=c;e.dispatchEvent(new Event('input'))}", name)
        else:
            admin.click(f'[data-palette="{name}"]')
        admin.click(f'[data-mode="{mode}"]')
        admin.click("#save-appearance")
        admin.locator("#theme-message").filter(has_text="Tema salvo").wait_for()
        assert writes[-1] == {"booking_theme": name, "booking_mode": mode}
        assert admin.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        page = ctx.new_page()
        page.goto(BASE + "/agendar/blackbarber")
        page.locator(".service-option").first.wait_for()
        if mode == "auto":
            page.emulate_media(color_scheme="dark")
        expected = "light" if mode == "light" else "dark"
        page.wait_for_selector(f'html[data-appearance="{expected}"]')
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        color = page.locator("html").evaluate("e=>e.style.getPropertyValue('--brand')")
        assert color == admin.locator("#custom-color").input_value()
        if not name.startswith("#"):
            page.screenshot(path=OUT / f"{name}-{mode}-{width}.png", animations="disabled")
        page.click("#booking-mode")
        assert page.get_attribute("html", "data-appearance") != expected
        assert shop["booking_mode"] == mode
        page.close()
    assert not errors, errors
    assert len(writes) == 5
    ctx.close()
    print("PASS", width, flush=True)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for dims in [(1440, 960), (390, 844), (360, 800), (768, 1024), (1024, 900), (1920, 1080)]:
            verify(browser, *dims)
        browser.close()
