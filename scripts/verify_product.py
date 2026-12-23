"""Product checks with synthetic data. Run with python -m scripts.verify_product."""
import json
import threading
import time
from datetime import date, datetime, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts" / "product-redesign"


def verify_storefront(browser, base, width, height):
    page = browser.new_page(viewport={"width": width, "height": height}, service_workers="block",
                            reduced_motion="reduce")
    page.set_default_timeout(6000)
    errors, checkouts = [], []
    checkout_status = 200
    registrations = []
    google_enabled = width in (390, 1024, 1920)
    page.on("pageerror", lambda error: errors.append(str(error)))

    def storefront_route(route):
        path = urlparse(route.request.url).path
        if not route.request.url.startswith(base + "/"):
            route.abort()
        elif path in ("/assets/fluxo-tour.mp4", "/assets/fluxo-painel.mp4"):
            # Stream media from the local fixture server instead of copying each
            # video through Playwright on every seek.
            route.continue_(url=base + "/app/static" + path)
        elif path == "/api/config/status":
            route.fulfill(json={"google_oauth": {"configured": google_enabled}})
        elif path == "/api/auth/login":
            route.fulfill(status=401, json={"detail": "Credenciais de teste inválidas"})
        elif path == "/api/auth/register":
            registrations.append(route.request.post_data_json)
            route.fulfill(json={"email_sent": True})
        elif path == "/api/billing/checkout":
            checkouts.append(route.request.post_data_json)
            if checkout_status == 200:
                route.fulfill(json={"url": base + "/checkout-test"})
            else:
                route.fulfill(status=checkout_status, json={"detail": "Resposta de teste"})
        elif path == "/checkout-test":
            route.fulfill(content_type="text/html", body="Checkout de teste")
        else:
            file = ROOT / "app/static" / (path.lstrip("/") or "landing.html")
            if file.is_file():
                route.fulfill(path=str(file))
            else:
                route.abort()

    page.route("**/*", storefront_route)
    page.goto(base + "/")
    page.evaluate("document.fonts.ready")
    assert page.locator(".site-logo img").evaluate("el => el.complete && el.naturalWidth > 0")
    assert page.locator(".days button").count() == 7
    page.locator(".days button").nth(3).click()
    assert page.locator(".days button").nth(3).get_attribute("aria-pressed") == "true"
    page.locator(".days button").nth(1).click()
    page.evaluate("scrollTo(0,0)")
    assert page.locator(".machine").evaluate("el => getComputedStyle(el).animationName === 'none'")
    assert page.locator(".headline h1").evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
    assert page.locator(".pitch .start").evaluate("el => el.getBoundingClientRect().bottom <= innerHeight"), width
    assert page.locator("#sample-booking img").evaluate_all("els => els.every(el => el.naturalWidth > 0)")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), width
    page.screenshot(path=str(ARTIFACTS / f"home-{width}.png"), animations="disabled")

    def check_access(name):
        assert page.locator(".auth-content").evaluate(
            "el => el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1"
        ), (width, name)
        page.screenshot(path=str(ARTIFACTS / f"{name}-{width}.png"), animations="disabled")

    login_link = page.locator(".login-link:visible, .footer-access button:visible").first
    login_link.click()
    assert page.is_visible("[data-google-login]") == google_enabled
    assert page.is_visible("#login-form .auth-divider") == google_enabled
    check_access("entrar")
    page.fill("#email", "teste@example.test")
    page.fill("#password", "senha-simulada")
    page.click('[data-password-toggle="password"]')
    assert page.get_attribute("#password", "type") == "text"
    page.click('[data-password-toggle="password"]')
    assert page.get_attribute("#password", "type") == "password"
    page.click("#login-form .form-submit")
    page.locator("#login-error").wait_for()
    page.click("#forgot-password")
    assert page.input_value("#forgot-email") == "teste@example.test"
    page.click("#forgot-back")
    page.click("#show-register")
    check_access("equipe")
    page.click('#team-size-picker button[value="duo"]')
    assert page.input_value("#register-plan") == "profissional"
    assert page.input_value("#register-email") == "teste@example.test"
    assert page.is_visible("[data-google-register]") == google_enabled
    page.click("#change-recommended-plan")
    assert page.is_hidden('#register-plan-options input[value="essencial"]')
    page.click('#register-plan-options input[value="premium"]')
    assert page.input_value("#register-plan") == "premium"
    page.fill("#register-name", "Teste Local")
    page.fill("#shop-name-register", "Barbearia de Teste")
    page.fill("#register-password", "frase-de-teste-local")
    page.click("#register-form .form-submit")
    page.locator("#verification-step").wait_for()
    assert registrations == [{"plano": "premium", "email": "teste@example.test",
                              "barbearia_nome": "Barbearia de Teste", "nome": "Teste Local",
                              "telefone": "", "senha": "frase-de-teste-local"}]
    assert page.inner_text("#verification-email") == "teste@example.test"
    page.keyboard.press("Escape")
    assert page.is_hidden("#auth-modal")
    assert login_link.evaluate("el => el === document.activeElement")
    if page.is_visible("#menu-toggle"):
        page.click("#menu-toggle")
        page.click('#site-nav a[href="#produto"]')
        assert page.get_attribute("#menu-toggle", "aria-expanded") == "false"
    page.locator("#sample-booking label").nth(1).click()
    page.locator("#sample-slots label").last.click()
    page.click("#sample-booking button")
    assert page.inner_text("#sample-summary") == "Corte e barba · Amanhã às 17:00 · R$ 50"
    page.click(".try-again")
    assert page.is_visible("#sample-booking")
    assert page.locator("#recursos article").count() == 5
    assert page.locator(".chapters button:visible").count() == 4
    for role in ("cliente", "dono"):
        page.click(f'.tour-switch button[aria-controls="tour-{role}"]')
        active = page.locator(".tutorial:visible")
        assert active.get_attribute("id") == f"tour-{role}"
        assert page.locator(".tutorial[hidden] video").evaluate("v => v.paused")
        active.locator(".chapters button").nth(2).click()
        page.wait_for_function("() => {const v = document.querySelector('.tutorial:not([hidden]) video');"
                               "return v.currentTime > 4 && !v.paused && v.videoWidth === 1920;}")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), width
    page.click('[aria-controls="tour-cliente"]')
    assert page.locator("#tour-panel").evaluate("v => v.paused")
    page.evaluate("localStorage.setItem('selectedTeamSize','solo')")
    page.click('[data-plan="premium"]')
    assert page.input_value("#register-plan") == "premium"
    assert "64,90" in page.inner_text("#recommended-plan-price")
    page.click("#modal-close")
    page.click('[data-plan="essencial"]')
    page.fill("#register-name", "Teste de volta")
    page.click("#change-team")
    page.locator("#team-size-picker button").last.click()
    assert page.is_visible("#plan-adjustment")
    assert page.input_value("#register-plan") == "premium"
    assert page.is_hidden("#change-recommended-plan")
    page.click("#change-team")
    page.locator("#team-size-picker button").first.click()
    assert page.input_value("#register-name") == "Teste de volta"
    assert page.input_value("#register-plan") == "essencial"
    assert page.is_hidden("#plan-adjustment")
    page.click("#modal-close")
    assert not checkouts
    page.evaluate("localStorage.setItem('token','fixture')")
    for plan in ("essencial", "profissional", "premium"):
        page.click(f'[data-plan="{plan}"]')
        page.wait_for_url(base + "/checkout-test")
        assert checkouts.pop() == {"plan": plan}
        page.goto(base + "/")
    checkout_status = 409
    page.click('[data-plan="profissional"]')
    page.locator("#checkout-primary").wait_for()
    assert page.inner_text("#checkout-title") == "Você já tem uma assinatura."
    assert page.is_hidden("#checkout-plan-summary")
    assert checkouts.pop() == {"plan": "profissional"}
    page.click("#modal-close")
    checkout_status = 401
    page.click('[data-plan="essencial"]')
    page.locator("#login-form").wait_for()
    assert page.evaluate("localStorage.getItem('token')") is None
    assert checkouts.pop() == {"plan": "essencial"}
    page.goto(base + "/?checkout=cancelado")
    page.locator("#checkout-primary").wait_for()
    assert "Retomar ativação" in page.inner_text("#checkout-primary")
    page.goto(base + "/?checkout=sucesso")
    page.locator("#checkout-primary").wait_for()
    assert "link de retorno está incompleto" in page.inner_text("#checkout-description")
    page.click("#checkout-primary")
    page.locator("#login-form").wait_for()
    assert not errors and not checkouts, (errors, checkouts)
    page.close()


def swipe_agenda(page, direction):
    """Dispatch a single-finger horizontal gesture over the date strip in Chromium."""
    strip = page.locator("#agenda-strip")
    strip.scroll_into_view_if_needed()
    rect = strip.bounding_box()
    x, y = rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2
    session = page.context.new_cdp_session(page)
    try:
        for kind, offset in [("touchStart", 0), ("touchMove", 35), ("touchMove", 92), ("touchEnd", 92)]:
            points = [] if kind == "touchEnd" else [{"x": x + direction * offset, "y": y}]
            session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
    finally:
        session.detach()


def run():
    from app.services.email import _email_html

    email_html = _email_html({
        "id": 42,
        "cliente_nome": "Cliente de teste",
        "data_hora": datetime(2026, 12, 3, 15),
        "servico": "Corte e barba",
        "preco": 70,
        "barbeiro_nome": "Profissional de teste",
        "barbearia_nome": "Barbearia Central",
        "barbearia_telefone": "(11) 99999-9999",
    })
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            for width, height in [(360, 800), (390, 844), (768, 1024), (1024, 900), (1440, 900), (1920, 1080)]:
                verify_storefront(browser, base, width, height)
            print("PASS: storefront, simulation, walkthrough video and simulated checkout for every plan at six widths")
            for width, height in [(360, 800), (390, 844), (768, 1024), (1024, 900), (1440, 900), (1920, 1080)]:
                page = browser.new_page(viewport={"width": width, "height": height}, service_workers="block")
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                pending = []
                submissions = []
                blackbarber = width in (360, 390, 1440, 1920)
                mobile_blackbarber = blackbarber and width <= 680
                slug = "blackbarber" if blackbarber else "central"
                old_logo = base + "/uploads/old-shop-logo.png"
                def route_request(route):
                    path = urlparse(route.request.url).path
                    if path.startswith("/agendar/"):
                        route.fulfill(path=str(ROOT / "app/static/cliente.html"), content_type="text/html")
                    elif path.startswith("/api/public/"):
                        if path.endswith("/servicos"):
                            data = [{"id": 1, "nome": "Corte masculino", "preco": 45, "duracao_minutos": 30}, {"id": 2, "nome": "Corte e barba", "preco": 70, "duracao_minutos": 60}]
                        elif path.endswith("/profissionais"):
                            data = [{"id": 1, "nome": "Leonardo"}]
                        elif path.endswith("/horarios"):
                            pending.append(route)
                            return
                        elif path.endswith("/agendamentos"):
                            submissions.append(route.request.post_data_json)
                            if len(submissions) == 1:
                                route.fulfill(status=409, json={"detail": "Horário indisponível"})
                                return
                            data = {"id": 42}
                        else:
                            data = {"nome": "BlackBarber" if blackbarber else "Barbearia Central",
                                    "endereco": "Rua Central, 100", "telefone": "11999999999",
                                    "logo_url": old_logo}
                        route.fulfill(body=json.dumps(data), content_type="application/json")
                    elif route.request.url == old_logo:
                        route.fulfill(status=404)
                    else:
                        relative = path.lstrip("/")
                        file = ROOT / "app/static" / relative
                        if file.is_file():
                            route.fulfill(path=str(file))
                        else:
                            route.continue_()
                page.route(base + "/**", route_request)
                page.goto(f"{base}/agendar/{slug}")
                page.wait_for_function("document.querySelector('#booking-cover').naturalWidth > 0")
                cover = page.locator("#booking-cover")
                if blackbarber:
                    assert cover.get_attribute("src").endswith("/blackbarber-cover.webp")
                    assert cover.evaluate("(image) => [image.naturalWidth, image.naturalHeight]") == [1536, 1024]
                    assert cover.bounding_box()["width"] > cover.bounding_box()["height"]
                    page.screenshot(path=str(ARTIFACTS / f"blackbarber-cover-{width}.png"), animations="disabled")
                else:
                    assert cover.get_attribute("src").endswith("/barber-hero.webp")
                lookup_trigger = "#nav-reservations" if mobile_blackbarber else "#find"
                page.click(lookup_trigger)
                assert urlparse(page.locator("#lookup-whatsapp").get_attribute("href")).path == "/5511999999999"
                page.locator("#lookup .close").click()
                if mobile_blackbarber:
                    assert page.is_visible("#mobile-map")
                    assert page.get_attribute("#mobile-map", "href") == page.get_attribute("#shop-map", "href")
                    assert page.locator(lookup_trigger).evaluate("(button) => document.activeElement === button")
                page.locator(".service-option").first.click()
                page.locator(".professional").first.click()
                page.wait_for_timeout(50)
                if mobile_blackbarber:
                    page.locator("#change-booking-selection").click()
                page.locator(".service-option").nth(1).click()
                if mobile_blackbarber:
                    page.locator(".professional").first.click()
                page.wait_for_timeout(50)
                assert len(pending) == (3 if mobile_blackbarber else 2)
                pending[-1].fulfill(json={"horarios": ["14:00"]})
                page.wait_for_timeout(50)
                for stale in pending[:-1]:
                    stale.fulfill(json={"horarios": ["09:00"]})
                page.wait_for_timeout(100)
                visible_slots = page.locator(".slot:visible")
                assert visible_slots.first.inner_text() == "14:00", "Stale availability overwrote current service"
                request_count = len(pending)
                if mobile_blackbarber:
                    current_month = page.locator("#calendar-month").inner_text()
                    assert page.locator("#previous-month").is_disabled()
                    assert page.locator('.calendar-day[aria-current="date"]').count() == 1
                    page.locator("#next-month").click()
                    assert page.locator("#calendar-month").inner_text() != current_month
                    page.locator("#previous-month").click()
                    assert page.locator("#calendar-month").inner_text() == current_month
                    page.locator("#next-month").click()
                    assert len(pending) == request_count, "Browsing months queried availability"
                    date_list = "#calendar-days"
                    date_button = page.locator(f"{date_list} [data-date]:enabled").first
                    assert date_button.bounding_box()["height"] >= 44
                else:
                    date_list = "#quick-dates"
                    date_button = page.locator(f"{date_list} [data-date]").nth(1)
                selected_day = date_button.get_attribute("data-date")
                with page.expect_request(lambda request: "/horarios?" in request.url):
                    date_button.click()
                page.locator(f'{date_list} [data-date="{selected_day}"][aria-pressed="true"]').wait_for()
                assert len(pending) == request_count + 1
                assert parse_qs(urlparse(pending[-1].request.url).query)["data"] == [selected_day]
                pending[-1].fulfill(json={"horarios": []})
                with page.expect_request(lambda request: "/horarios?" in request.url):
                    page.locator("#slots button").click()
                next_day = (date.fromisoformat(selected_day) + timedelta(days=1)).isoformat()
                assert page.input_value("#date") == next_day
                assert parse_qs(urlparse(pending[-1].request.url).query)["data"] == [next_day]
                pending[-1].fulfill(json={"horarios": ["11:30", "12:00", "17:30", "18:00"] if mobile_blackbarber else ["14:00"]})
                visible_slots.first.wait_for()
                if mobile_blackbarber:
                    assert visible_slots.all_inner_texts() == ["11:30"]
                    page.get_by_role("button", name="Tarde", exact=True).click()
                    assert visible_slots.all_inner_texts() == ["12:00", "17:30"]
                    page.get_by_role("button", name="Noite", exact=True).click()
                    assert visible_slots.all_inner_texts() == ["18:00"]
                page.screenshot(path=str(ARTIFACTS / f"booking-{width}.png"), full_page=True, animations="disabled")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Booking overflow at {width}"
                visible_slots.first.click()
                assert visible_slots.first.get_attribute("aria-pressed") == "true"
                if mobile_blackbarber:
                    next_step = page.locator("#to-details").bounding_box()
                    bottom_nav = page.locator(".booking-nav").bounding_box()
                    assert next_step["y"] + next_step["height"] <= bottom_nav["y"]
                    chosen_slot = visible_slots.first.bounding_box()
                    actions = page.locator("#booking-actions").bounding_box()
                    assert chosen_slot["y"] + chosen_slot["height"] <= actions["y"]
                    page.screenshot(path=str(ARTIFACTS / f"blackbarber-calendar-{width}.png"), animations="disabled")
                page.click("#to-details")
                page.fill("#name", "Cliente de teste")
                page.fill("#phone", "11999999999")
                page.fill("#client-email", "invalido")
                page.click("#to-review")
                assert page.locator("#client-email").evaluate("(field) => document.activeElement === field")
                page.fill("#client-email", "teste@example.com")
                page.click("#to-review")
                if blackbarber:
                    mark = page.locator("#review .review-logo img")
                    mark.wait_for()
                    assert mark.get_attribute("src").endswith("/blackbarber-mark.webp")
                    assert mark.evaluate("(image) => image.complete && image.naturalWidth > 0")
                    page.screenshot(path=str(ARTIFACTS / f"blackbarber-review-{width}.png"), animations="disabled")
                else:
                    fallback = page.locator("#review .review-logo")
                    assert fallback.inner_text() == "BC"
                    assert fallback.locator("img").count() == 0
                page.click('.review-actions [data-back="2"]')
                assert page.input_value("#client-email") == "teste@example.com"
                page.click("#to-review")
                page.click('.review-actions [data-back="1"]')
                assert page.is_enabled("#to-details")
                page.click("#to-details")
                assert page.input_value("#name") == "Cliente de teste"
                page.click("#to-review")
                page.click("#confirm")
                page.locator('[data-step="1"] .error').get_by_text("Horário indisponível").wait_for()
                pending[-1].fulfill(json={"horarios": ["15:00"]})
                visible_slots.first.click()
                if mobile_blackbarber:
                    assert page.get_by_role("button", name="Manhã", exact=True).is_disabled()
                    assert page.get_by_role("button", name="Noite", exact=True).is_disabled()
                page.click("#to-details")
                assert page.locator("#client-email").input_value() == "teste@example.com"
                page.check("#whatsapp-opt-in")
                page.click("#to-review")
                page.click("#confirm")
                page.locator("#success:not(.hidden)").wait_for()
                assert "#0042" in page.locator("#summary").inner_text()
                if blackbarber:
                    page.locator("#summary .summary-shop-logo img[src$='blackbarber-mark.webp']").wait_for()
                    assert page.locator(".identity-logo").get_attribute("src").endswith("blackbarber-mark.webp")
                assert [item["whatsapp_autorizado"] for item in submissions] == [False, True]
                assert submissions[1]["cliente_email"] == "teste@example.com"
                contact = urlparse(page.locator("#whatsapp").get_attribute("href"))
                assert contact.netloc == "wa.me" and contact.path == "/5511999999999"
                assert "#0042" in parse_qs(contact.query)["text"][0]
                page.locator(".restart").scroll_into_view_if_needed()
                assert not errors, errors
                page.close()
            print("PASS: booking, dates, mobile calendar and shifts, conflict recovery, email and WhatsApp at 360, 390, 768, 1024, 1440, 1920px")
            for width, height in [(360, 800), (390, 844), (768, 1024), (1024, 900), (1440, 900), (1920, 1080)]:
                page = browser.new_page(viewport={"width": width, "height": height}, service_workers="block")
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.add_init_script("localStorage.setItem('token','synthetic-test'); localStorage.setItem('name','Leonardo'); localStorage.setItem('cortaflow-theme','light');")
                manual_appointments = []
                past_appointments = []
                suggestion_requests = []
                new_customers = []
                appointment_changes = []
                agenda_record = {}
                sample_week = []
                payment_events = []
                finance_queries = []
                delayed_weeks = []
                delay_week_requests = False
                billing_status = "trialing"
                checkout_attempts = []
                shop_slug = "blackbarber" if width in (390, 1440) else "central"
                panel_logo = "/assets/cortaflow-logo-transparent.png" if width == 768 else "/uploads/panel-logo-missing.png"
                expected_logo = (
                    panel_logo if width == 768 else "/assets/blackbarber-mark.webp"
                    if shop_slug == "blackbarber" else "/assets/cortaflow-icon-default.png"
                )
                def panel_route(route):
                    path = urlparse(route.request.url).path
                    if path.startswith("/api/"):
                        if path == "/api/painel/contexto":
                            data = {"perfil": "administrador", "nome": "Leonardo", "barbearia_id": 1,
                                    "assinatura": {"active": True, "plan": "premium",
                                                   "features": ["relatorios", "financeiro", "exportacoes", "anual"]}}
                        elif path == "/api/painel/resumo":
                            data = {"total": 270, "cortes": 6, "agendamentos": [agenda_record] if agenda_record else [],
                                    "estoque": [], "fidelidade": []}
                        elif path == "/api/billing/subscription":
                            data = {"active": billing_status in ("active", "trialing"), "plan": "premium",
                                    "managed_by_stripe": True, "status": billing_status,
                                    "current_period_end": "2027-01-05T15:00:00Z",
                                    "features": ["relatorios", "financeiro", "exportacoes", "anual"]}
                        elif path == "/api/billing/checkout":
                            checkout_attempts.append(route.request.post_data_json)
                            route.fulfill(status=503, json={"detail": "Checkout simulado"})
                            return
                        elif path == "/api/billing/confirm":
                            route.fulfill(status=409, json={"detail": "Aguardando o webhook"})
                            return
                        elif path == "/api/barbearia/perfil":
                            data = {"nome": "BlackBarber" if shop_slug == "blackbarber" else "Barbearia Central",
                                    "slug": shop_slug, "logo_url": panel_logo, "telefone": "11999999999",
                                    "email_notificacoes": "teste@example.com"}
                        elif path == "/api/barbearia/barbeiros":
                            data = [{"id": 1, "nome": "Leonardo", "ativo": True, "comissao_percentual": 40}]
                        elif path == "/api/barbearia/horarios-funcionamento":
                            data = [{"dia_semana": d, "ativo": d < 6, "hora_inicio": "08:00",
                                     "hora_fim": "20:00"} for d in range(7)]
                        elif path == "/api/barbearia/pausas-almoco":
                            patch = route.request.post_data_json
                            assert patch["barbeiro_ids"] == [1] and patch["dias"] == list(range(5))
                            assert patch["inicio"] == "12:00" and patch["fim"] == "12:40"
                            pauses = {str(d): {"inicio": "12:00", "fim": "12:40"} for d in range(5)}
                            data = {"profissionais": [{"id": 1, "pausas_almoco": pauses}], "reservas_existentes": 1}
                        elif path == "/api/servicos":
                            data = [{"id": 7, "nome": "Corte", "preco": 30, "duracao_minutos": 30, "ativo": True}]
                        elif path == "/api/clientes":
                            if route.request.method == "POST":
                                new_customers.append(route.request.post_data_json)
                                data = {"id": 9, **new_customers[-1]}
                            else:
                                data = [{"id": 8, "nome": "João Teste", "telefone": "11999999999", "email": "joao@example.com"}]
                        elif path == "/api/agendamentos/horarios-disponiveis":
                            params = parse_qs(urlparse(route.request.url).query)
                            assert params["barbeiro_id"] == ["1"] and params["servico_id"] == ["7"]
                            suggestion_requests.append(params["data"][0])
                            data = {"horarios": ["14:30"]}
                        elif path == "/api/agendamentos/realizados" and route.request.method == "POST":
                            past_appointments.append(route.request.post_data_json)
                            data = {**past_appointments[-1], "id": 43, "status": "concluido", "preco": 30,
                                    "barbeiro_nome": "Leonardo", "servico": "Corte"}
                            agenda_record.update(data)
                        elif path == "/api/agendamentos" and route.request.method == "POST":
                            manual_appointments.append(route.request.post_data_json)
                            data = {"id": 42}
                            agenda_record.update(manual_appointments[-1], id=42, status="agendado",
                                                 barbeiro_nome="Leonardo", servico="Corte", preco=30)
                        elif path == "/api/agendamentos/semana":
                            if delay_week_requests:
                                delayed_weeks.append(route)
                                return
                            data = [agenda_record] if agenda_record else sample_week
                        elif path == "/api/agendamentos/42":
                            appointment_changes.append(route.request.method)
                            status = "cancelado" if route.request.method == "DELETE" else route.request.post_data_json["status"]
                            agenda_record.update(status=status)
                            data = agenda_record
                        elif path == "/api/agendamentos/42/concluir":
                            appointment_changes.append(route.request.post_data_json["forma_pagamento"])
                            pending = appointment_changes[-1] == "pendente"
                            agenda_record.update(status="concluido", pagamento_pendente=pending,
                                                 forma_pagamento=None if pending else appointment_changes[-1])
                            payment_events.insert(0, {"acao": "pendente" if pending else "registrado",
                                                      "forma_nova": agenda_record["forma_pagamento"],
                                                      "criado_em": "2026-12-04T15:00:00Z", "usuario_nome": "Leonardo"})
                            data = {"agendamento": agenda_record}
                        elif path == "/api/agendamentos/42/pagamento":
                            change = route.request.post_data_json
                            previous = agenda_record["forma_pagamento"]
                            agenda_record.update(forma_pagamento=change["forma_pagamento"], pagamento_pendente=False,
                                                 pago_em="2026-12-04T15:00:00Z")
                            payment_events.insert(0, {"acao": "corrigido" if previous else "registrado",
                                                      "forma_anterior": previous, "forma_nova": change["forma_pagamento"],
                                                      "criado_em": "2026-12-04T15:00:00Z", "usuario_nome": "Leonardo",
                                                      "motivo": change.get("motivo")})
                            data = {"agendamento": agenda_record}
                        elif path == "/api/agendamentos/42/pagamento/historico":
                            data = {"historico": payment_events}
                        elif path == "/api/financeiro/caixa-hoje":
                            amount = agenda_record.get("preco", 0)
                            pending = agenda_record.get("pagamento_pendente", False)
                            method = agenda_record.get("forma_pagamento")
                            cash_day = parse_qs(urlparse(route.request.url).query).get("data", ["2026-12-04"])[0]
                            if cash_day != "2026-12-04":
                                method = None
                            data = {"data": cash_day, "recebido": amount if method else 0,
                                    "a_receber": amount if pending else 0, "pendencias": [agenda_record] if pending else [],
                                    "recebimentos": [agenda_record] if method else [],
                                    "por_forma": {key: amount if method == key else 0 for key in ("pix", "dinheiro", "cartao")}}
                        elif path == "/api/financeiro/resumo":
                            query = parse_qs(urlparse(route.request.url).query)
                            finance_queries.append(query)
                            method = agenda_record.get("forma_pagamento")
                            data = {"inicio": "2025-12-01", "fim": "2026-01-01", "periodo": "mensal",
                                    "atendimentos_detalhes": [{"data_hora": f"2025-12-{i:02d}T10:00", "preco": 10}
                                                              for i in range(1, 9)],
                                    "vendas_detalhes": [{"data_hora": "2025-12-01T12:00", "total_venda": 10}],
                                    "despesas": [{"id": 3, "data": "2025-12-01", "valor": 20, "categoria": "outros",
                                                 "descricao": "Conta de teste"}],
                                    "atendimentos": 8, "profissional": "Leonardo" if "barbeiro_id" in query else None,
                                    "periodo_label": "29/12/2025 a 03/01/2026" if query.get("data_inicio") == ["2025-12-29"] else "Período de teste",
                                    "faturamento_total": 90, "faturamento_servicos": 80, "faturamento_produtos": 10,
                                    "comissoes": 35, "custos_produtos": 5, "despesas_total": 20, "lucro_liquido": 30,
                                    "margem_liquida": 33.333, "recebimentos_servicos": {key: 30 if method == key else 0
                                    for key in ("pix", "dinheiro", "cartao", "sem_registro")}}
                        elif path == "/api/relatorios/dia":
                            data = {"total": {"total": 270, "cortes": 6}}
                        elif path == "/api/relatorios/periodo":
                            params = parse_qs(urlparse(route.request.url).query)
                            period = params["periodo"][0]
                            year, month = int(params["ano"][0]), int(params["mes"][0])
                            buckets = [date(year, i, 1) if period == "anual" else date(year, month, i) for i in (1, 2)]
                            data = {
                                "periodo": period, "total": {"atendimentos": 2, "faturamento": 80, "ticket_medio": 40},
                                "pontos": [{"periodo": day.isoformat(), "atendimentos": 1, "faturamento": amount}
                                           for day, amount in zip(buckets, (50, 30))],
                                "por_barbeiro": [{"nome": "Leonardo", "cortes": 2, "faturamento": 80}],
                            }
                        elif path == "/api/push/config":
                            data = {"enabled": False}
                        else:
                            data = []
                        route.fulfill(body=json.dumps(data), content_type="application/json")
                    else:
                        file = ROOT / "app/static" / path.lstrip("/")
                        if file.is_file():
                            route.fulfill(path=str(file))
                        else:
                            route.continue_()
                page.route(base + "/**", panel_route)
                page.goto(base + "/app/static/index.html")
                try:
                    page.locator("#revenue").filter(has_text="270").wait_for(timeout=5000)
                    for selector in ("#admin-shop-logo", "#account-logo-preview"):
                        page.wait_for_function(
                            "([selector, path]) => { const logo = document.querySelector(selector); return logo.getAttribute('src') === path && logo.naturalWidth > 0; }",
                            arg=[selector, expected_logo],
                            timeout=5000,
                        )
                except Exception:
                    page.screenshot(path=str(ARTIFACTS / "panel-debug.png"), full_page=True, animations="disabled")
                    print("Panel errors:", errors, "Toast:", page.locator("#toast").text_content())
                    raise
                page.locator(".clip-brief [data-install-app]").click()
                page.locator("#pwa-install-dialog").wait_for(timeout=3000)
                page.keyboard.press("Escape")
                page.locator("#clip-return").click()
                page.wait_for_function("document.querySelector('#return-count').textContent.length > 0")
                page.evaluate("""() => {
                    customerClients = [16,31,61,90].map((days,i) => ({
                        id:i, nome:'Teste '+i, telefone:'55999999999', whatsapp_autorizado:i===1,
                        ultima_visita:new Date(Date.now()-days*86400000).toISOString(),
                        proximo_agendamento:i===3 ? '2099-01-01' : null
                    }));
                    renderClients();
                }""")
                assert page.locator("#client-grid article").count() == 2
                assert page.locator("#client-grid a").count() == 1
                assert "wa.me/5555999999999" in page.locator("#client-grid a").get_attribute("href")
                for days, count in [(60,1),(15,3),(0,4)]:
                    page.locator(f'[data-away="{days}"]').click()
                    assert page.locator("#client-grid article").count() == count
                page.evaluate("customerClients=[]; show('dashboard'); window.scrollTo({top:0,behavior:'instant'})")
                page.locator("#clip-forecast").wait_for()
                for theme in ["light", "dark"]:
                    if theme == "dark":
                        page.click("#theme-toggle")
                    page.screenshot(path=str(ARTIFACTS / f"panel-{theme}-{width}.png"), full_page=True, animations="disabled")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Panel overflow at {width}"
                if width < 821:
                    page.click("#menu")
                page.click('[data-view="relatorios"]')
                page.locator("#ins-body").wait_for()
                page.select_option("#report-year", str(date.today().year - 1))
                page.locator("#ins-body").wait_for()
                assert page.locator("#ins-prev svg").is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Insights overflow at {width}"
                chart = page.locator("#revenue-chart [role=slider]")
                chart.press("Home")
                assert "50,00" in chart.get_attribute("aria-valuetext")
                chart.press("ArrowRight")
                assert "80,00" in chart.get_attribute("aria-valuetext")
                page.click("#ins-single")
                chart.press("Home")
                chart.press("ArrowRight")
                assert "30,00" in chart.get_attribute("aria-valuetext")
                page.select_option("#report-period", "anual")
                page.locator("#ins-single").filter(has_text="Por mês").wait_for()
                assert page.locator("#report-month").is_hidden()
                page.click("#ins-toggle")
                assert page.locator("#ins-table tbody tr").count() == 12
                assert "80,00" in page.locator("#ins-table tbody tr").nth(1).inner_text()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                page.click("#ins-toggle")
                if width < 821:
                    page.click("#menu")
                shop_day = page.input_value("#agenda-date")
                for i, status in enumerate(("cancelado", "concluido", "nao_compareceu", "confirmado")):
                    sample_week.append({"id": 100 + i, "data_hora": shop_day + "T23:59:00",
                                        "cliente_nome": "Teste " + str(i), "status": status, "barbeiro_id": 1,
                                        "barbeiro_nome": "Leonardo", "servico": "Corte", "preco": 30})
                page.click('[data-view="agenda"]')
                page.locator("#agenda:not(.hidden)").wait_for()
                upcoming = page.locator(".agenda-card.is-next:visible")
                upcoming.wait_for(timeout=5000)
                assert "Teste 3" in upcoming.inner_text()
                assert "Teste 3" in page.inner_text("#agenda-jump")
                page.click("#agenda-jump")
                assert upcoming.evaluate("el => document.activeElement === el")
                page.evaluate("window.scrollTo(0,0)")
                assert page.is_visible("#agenda-columns") == (width >= 1024)
                if width >= 1024:
                    page.click("#agenda-columns")
                    assert page.locator(".op-column-date").count() == 7
                    assert page.locator("#agenda-week").evaluate("el => getComputedStyle(el).display === 'grid'")
                    page.locator('.op-column-date[aria-current="date"]').click()
                    assert page.get_attribute("#agenda-one", "aria-pressed") == "true"
                else:
                    swipe_agenda(page, -1)
                    tomorrow = (date.fromisoformat(shop_day) + timedelta(days=1)).isoformat()
                    page.locator(f'#agenda-strip [data-day="{tomorrow}"][aria-pressed="true"]').wait_for(timeout=5000)
                    swipe_agenda(page, 1)
                    upcoming.wait_for(timeout=5000)
                    assert page.input_value("#agenda-date") == shop_day
                sample_week.clear()
                page.screenshot(path=str(ARTIFACTS / f"agenda-{width}.png"), full_page=True, animations="disabled")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Agenda overflow at {width}"
                page.locator('[data-agenda-professional="1"]').click()
                assert page.locator("#agenda-strip button").count() == 7
                page.click("#agenda-all")
                assert page.locator("#agenda-week .op-day:visible").count() == 7
                first_day = page.locator("#agenda-strip button").first
                first_day.click()
                assert page.input_value("#agenda-date") == first_day.get_attribute("data-day")
                assert page.locator("#agenda-week .op-day:visible").count() == 1
                before_cut = len(suggestion_requests)
                page.click('#agenda .op-actions [data-action="past-cut"]')
                assert page.locator("#appointment-suggestions").is_hidden()
                assert page.input_value('#modal-form [name="appointment_date"]') == page.input_value("#agenda-date")
                assert page.locator('#modal-form [value="realizado"]').is_checked()
                assert len(suggestion_requests) == before_cut
                page.click("#modal-close")
                page.click("#agenda-today")
                page.locator("#agenda-calendar").wait_for()
                page.click("#agenda .lunch-open")
                assert page.is_disabled('[data-lunch-day="6"]')
                page.click('[data-lunch-day="5"]')
                page.click('[data-minutes="40"]')
                assert page.input_value("#lunch-end") == "12:40"
                assert page.locator("#modal").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                page.screenshot(path=str(ARTIFACTS / f"almoco-{width}.png"), animations="disabled")
                page.click("#modal-submit")
                page.locator("#lunch-conflicts").wait_for()
                assert page.locator("#agenda-week .lunch-line").count() == 5
                page.click("#agenda .lunch-open")
                assert page.input_value("#lunch-end") == "12:40"
                page.click("#lunch-remove")
                assert page.is_hidden("#lunch-hours")
                page.click("#modal-close")
                form = page.locator("#modal-form")
                page.locator('#agenda .section-heading [data-action="add-appointment"]').click()
                page.get_by_role("button", name="14:30").wait_for()
                form.get_by_text("Lançar corte feito", exact=True).click()
                assert form.locator("#appointment-suggestions").is_hidden()
                assert not form.locator('[name="cliente_telefone"]').evaluate("(input) => input.required")
                today = date.fromisoformat(form.locator('[name="appointment_date"]').get_attribute("max"))
                past_day = (today - timedelta(days=1)).isoformat()
                initial_queries = len(suggestion_requests)
                form.locator('[name="appointment_date"]').fill(past_day)
                form.locator('[name="appointment_time"]').fill("09:10")
                form.locator('[name="cliente_nome"]').fill("Corte avulso teste")
                form.locator(".payment-option").filter(has_text="Pix").click()
                assert form.evaluate("(form) => form.scrollWidth <= form.clientWidth + 1")
                if width in (390, 1440):
                    page.locator("#modal").screenshot(path=str(ARTIFACTS / f"past-appointment-{width}.png"))
                form.get_by_role("button", name="Lançar corte", exact=True).click()
                page.locator("#modal").wait_for(state="hidden")
                assert len(suggestion_requests) == initial_queries
                assert past_appointments[0]["data_hora"] == past_day + "T09:10"
                assert past_appointments[0]["cliente_telefone"] == ""
                assert past_appointments[0]["forma_pagamento"] == "pix"
                assert not manual_appointments
                past_card = page.locator(".agenda-card:visible").filter(has_text="Corte avulso teste")
                past_card.get_by_text("Concluído", exact=True).wait_for()
                past_card.get_by_text("Pix", exact=True).wait_for()
                agenda_record.clear()
                page.click("#agenda-today")
                day_action = page.locator(".agenda-add-day:visible").last
                chosen_day = day_action.get_attribute("data-date")
                day_action.click()
                assert form.locator('[name="appointment_date"]').input_value() == chosen_day
                assert form.locator('[name="barbeiro_id"]').input_value() == "1"
                page.get_by_role("button", name="14:30").click()
                page.fill("#appointment-customer-search", "joao")
                page.get_by_role("button", name="João Teste").click()
                assert form.locator('[name="cliente_email"]').input_value() == "joao@example.com"
                assert form.evaluate("(form) => form.scrollWidth <= form.clientWidth + 1")
                page.get_by_role("button", name="Salvar agendamento").click()
                page.locator("#modal").wait_for(state="hidden")
                assert manual_appointments[0]["data_hora"] == chosen_day + "T14:30"
                assert manual_appointments[0]["cliente_telefone"] == "11999999999"
                card = page.locator(".agenda-card:visible").filter(has_text="João Teste")
                primary = card.get_by_role("button", name="Confirmar", exact=True)
                assert primary.inner_text().find("Confirmar") >= 0
                primary.click()
                page.get_by_role("dialog", name="Confirmar este horário?").wait_for()
                page.keyboard.press("Escape")
                primary.wait_for()
                assert not appointment_changes
                primary.click()
                page.get_by_role("button", name="Confirmar horário").click()
                card.get_by_role("button", name="Concluir", exact=True).wait_for()
                card.get_by_text("Mais ações", exact=True).click()
                card.get_by_role("button", name="Reagendar").click()
                assert form.locator('[name="data_hora"]').input_value() == chosen_day + "T14:30"
                page.click("#modal-close")
                card.get_by_role("button", name="Cancelar horário").click()
                page.get_by_role("dialog", name="Cancelar este horário?").get_by_role("button", name="Cancelar horário").click()
                card.get_by_text("Cancelado", exact=True).wait_for()
                assert appointment_changes == ["PUT", "DELETE"]
                page.fill("#agenda-search", "joao")
                card.wait_for()
                page.locator("#agenda-status").select_option("confirmado")
                page.get_by_text("Nenhum atendimento encontrado.", exact=False).wait_for()
                assert card.count() == 0
                page.locator("#agenda-status").select_option("cancelado")
                card.wait_for()
                page.click("#agenda-clear-search")
                assert page.locator("#agenda-search").input_value() == ""
                selected_date = page.locator("#agenda-date").input_value()
                delay_week_requests = True
                week_api = "**/api/agendamentos/semana?**"
                with page.expect_request(week_api):
                    page.click("#agenda-next")
                with page.expect_request(week_api):
                    page.click("#agenda-prev")
                assert len(delayed_weeks) == 2
                delayed_weeks[1].fulfill(json=[agenda_record])
                page.locator('#agenda-calendar:not([aria-busy="true"])').wait_for()
                delayed_weeks[0].fulfill(json=[])
                page.wait_for_timeout(100)
                assert page.locator("#agenda-date").input_value() == selected_date
                assert card.count() == 1, "Resposta antiga substituiu a semana selecionada"
                delay_week_requests = False
                page.locator('#agenda [data-action="add-customer"]').click()
                form.locator('[name="cliente_nome"]').fill("Cliente Novo")
                form.locator('[name="cliente_telefone"]').fill("(11) 98888-1234")
                page.get_by_role("button", name="Cadastrar cliente").click()
                page.locator("#modal").wait_for(state="hidden")
                assert new_customers == [{"nome": "Cliente Novo", "telefone": "11988881234", "email": None}]
                agenda_record.update(status="confirmado")
                page.click("#agenda-today")
                card.get_by_role("button", name="Concluir", exact=True).click()
                page.get_by_role("button", name="Registrar e concluir").click()
                assert appointment_changes == ["PUT", "DELETE"]
                for method in ["Pix", "Dinheiro", "Cartão"]:
                    assert form.get_by_role("radio", name=method).is_visible()
                for icon in ["pix", "dinheiro", "cartao"]:
                    image = form.locator(f'.payment-icon img[src="/assets/payments/{icon}.svg"]')
                    assert image.is_visible()
                    assert image.evaluate("(image) => image.decode().then(() => image.naturalWidth === 48)")
                assert not form.locator(".payment-option input:checked").count()
                assert "30,00" in form.locator(".payment-summary-amount").inner_text()
                form.get_by_role("radio", name="Dinheiro").focus()
                page.keyboard.press("ArrowRight")
                assert form.get_by_role("radio", name="Cartão").is_checked()
                form.locator(".payment-option").filter(has_text="Pix").click()
                assert form.get_by_role("radio", name="Pix").is_checked()
                assert form.locator(".payment-check:visible").count() == 1
                page.locator("#modal").screenshot(path=str(ARTIFACTS / f"payment-{width}.png"))
                form.locator(".payment-option-pending").click()
                page.get_by_role("button", name="Concluir com pagamento pendente").click()
                card.get_by_text("Concluído", exact=True).wait_for()
                assert appointment_changes == ["PUT", "DELETE", "pendente"]
                card.get_by_text("Pagamento pendente", exact=True).wait_for()
                if width < 821:
                    page.click("#menu")
                page.click('[data-view="caixa"]')
                page.locator("#cash-outstanding").filter(has_text="30,00").wait_for()
                assert page.locator("#cash-received").inner_text().endswith("0,00")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Cash overflow at {width}"
                page.screenshot(path=str(ARTIFACTS / f"cash-pending-{width}.png"), full_page=True,
                                animations="disabled", style="#toast { visibility: hidden }")
                page.get_by_role("button", name="Registrar pagamento de João Teste").click()
                form.locator(".payment-option").filter(has_text="Pix").click()
                page.get_by_role("button", name="Registrar pagamento", exact=True).click()
                page.locator("#cash-received").filter(has_text="30,00").wait_for()
                assert page.locator("#cash-outstanding").inner_text().endswith("0,00")
                assert page.locator("#cash-method-totals > div").filter(has_text="Pix").inner_text().endswith("30,00")
                page.locator("#cash-filter-date").fill("2026-12-03")
                page.locator("#cash-filter-date").dispatch_event("change")
                page.locator('#cash-date[datetime="2026-12-03"]').wait_for()
                assert page.locator("#cash-received").inner_text().endswith("0,00")
                assert page.locator("#cash-received-empty").is_visible()
                page.click("#cash-refresh")
                page.locator('#cash-date[datetime="2026-12-03"]').wait_for()
                assert page.locator("#cash-filter-date").input_value() == "2026-12-03"
                page.click("#cash-today")
                page.locator('#cash-date[datetime="2026-12-04"]').wait_for()
                page.locator("#cash-received").filter(has_text="30,00").wait_for()
                page.get_by_role("button", name="Corrigir / histórico de João Teste").click()
                form.locator(".payment-option").filter(has_text="Cartão").click()
                form.get_by_role("button", name="Salvar correção").click()
                assert len(payment_events) == 2
                form.get_by_label("Motivo da correção").fill("Escolhido no caixa")
                form.get_by_role("button", name="Salvar correção").click()
                page.locator("#modal").wait_for(state="hidden")
                assert page.locator("#cash-method-totals > div").filter(has_text="Pix").inner_text().endswith("0,00")
                assert page.locator("#cash-method-totals > div").filter(has_text="Cartão").inner_text().endswith("30,00")
                page.screenshot(path=str(ARTIFACTS / f"cash-received-{width}.png"), full_page=True,
                                animations="disabled", style="#toast { visibility: hidden }")
                page.get_by_role("button", name="Corrigir / histórico de João Teste").click()
                form.get_by_text("Histórico de pagamento", exact=True).click()
                form.get_by_text("Pix → Cartão", exact=True).wait_for()
                form.get_by_text("Escolhido no caixa", exact=True).wait_for()
                form.get_by_text("Pagamento pendente", exact=True).wait_for()
                assert form.evaluate("(form) => form.scrollWidth <= form.clientWidth + 1")
                page.locator("#modal").screenshot(path=str(ARTIFACTS / f"payment-history-{width}.png"))
                page.click("#modal-close")
                if width < 821:
                    page.click("#menu")
                page.click('[data-view="financeiro"]')
                page.locator("#finance-payment-cartao").filter(has_text="30,00").wait_for()
                assert page.locator("#finance-payment-pix").inner_text().endswith("0,00")
                for selector, amount in (
                    ("#finance-revenue", "90,00"), ("#finance-outflows", "60,00"),
                    ("#finance-outflow-commissions", "35,00"), ("#finance-outflow-products", "5,00"),
                    ("#finance-outflow-expenses", "20,00"), ("#finance-profit", "30,00"),
                ):
                    assert page.locator(selector).inner_text().endswith(amount)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                flow = page.locator("#finance-breakdown [role=slider]")
                flow.press("Home")
                assert "20,00" in flow.get_attribute("aria-valuetext")
                assert flow.get_attribute("aria-valuemax") == "31"
                page.click("#finance-spend")
                assert page.inner_text("#finance-revenue").endswith("20,00")
                page.click("#finance-income")
                assert page.inner_text("#finance-revenue").endswith("90,00")
                page.click("#expense-list summary")
                assert "Conta de teste" in page.inner_text("#expense-list")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                page.select_option("#finance-period", "semana")
                page.locator("#finance-commission-total").filter(has_text="35,00").wait_for()
                monday = date.fromisoformat(page.input_value("#finance-start"))
                saturday = date.fromisoformat(page.input_value("#finance-end"))
                assert monday.weekday() == 0 and saturday == monday + timedelta(days=5)
                page.select_option("#finance-barber", "1")
                page.locator("#finance-settlement-title").filter(has_text="Comissão de Leonardo").wait_for()
                page.fill("#finance-start", "2025-12-29")
                page.fill("#finance-end", "2026-01-03")
                page.locator("#finance-status").wait_for(state="hidden")
                assert finance_queries[-1] == {"periodo": ["personalizado"], "barbeiro_id": ["1"],
                                               "data_inicio": ["2025-12-29"], "data_fim": ["2026-01-03"]}
                assert page.is_visible("#finance-settlement")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), width
                page.locator("#finance-settlement-title").click()
                page.locator(".finance-toolbar").scroll_into_view_if_needed()
                if width == 390:
                    page.wait_for_function("getComputedStyle(document.querySelector('#toast')).opacity === '0'")
                page.screenshot(path=str(ARTIFACTS / f"acerto-{width}.png"), animations="disabled")
                page.fill("#finance-end", "2025-12-28")
                assert page.is_visible("#finance-status") and not page.is_visible("#finance-settlement")
                assert not page.is_visible("#finance-outflow-commissions")
                page.select_option("#finance-period", "anual")
                page.locator("#finance-status").wait_for(state="hidden")
                assert not page.is_visible("#finance-start") and page.is_visible("#finance-year")
                if width < 821:
                    page.click("#menu")
                page.click('[data-view="assinatura"]')
                page.locator("#subscription-content").wait_for()
                assert page.text_content("#subscription-status-badge") == "TESTE GRÁTIS"
                assert page.text_content("#subscription-renewal-label") == "FIM DO TESTE"
                assert page.is_visible("#manage-subscription")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), width
                page.screenshot(path=str(ARTIFACTS / f"assinatura-{width}.png"), animations="disabled",
                                style="#toast { visibility: hidden }")
                billing_status = "past_due"
                page.evaluate("loadSubscription()")
                plan_button = page.locator('[data-subscription-plan="essencial"]')
                assert plan_button.is_disabled()
                billing_status = "canceled"
                page.evaluate("loadSubscription()")
                assert "reativação" in page.text_content("#subscription-renewal-note")
                assert not checkout_attempts
                with page.expect_response(lambda response: "/api/billing/checkout" in response.url):
                    plan_button.click()
                assert checkout_attempts == [{"plan": "essencial", "reactivate": True}]
                page.goto(base + "/app/static/index.html?checkout=sucesso&session_id=cs_test_pending")
                page.get_by_role("button", name="Verificar novamente").wait_for(timeout=5000)
                assert page.is_hidden("#subscription-content")
                assert len(checkout_attempts) == 1
                assert not errors, errors
                page.close()
            print("PASS: agenda, past appointments, customer registration, payments, cash, corrections and commission filters at 360, 390, 768, 1024, 1440, 1920px")
            for width in [390, 768, 1440]:
                page = browser.new_page(viewport={"width": width, "height": 900})
                page.route(base + "/**", lambda route: route.fulfill(path=str(ROOT / "app/static" / urlparse(route.request.url).path.lstrip("/"))) if (ROOT / "app/static" / urlparse(route.request.url).path.lstrip("/")).is_file() else route.continue_())
                page.goto(base + "/app/static/preview-design.html")
                page.screenshot(path=str(ARTIFACTS / f"landing-{width}.png"), full_page=True, animations="disabled")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Landing overflow at {width}"
                page.set_content(email_html)
                assert urlparse(page.get_by_role("link", name="(11) 99999-9999").get_attribute("href")).path == "/5511999999999"
                page.screenshot(path=str(ARTIFACTS / f"email-{width}.png"), full_page=True, animations="disabled")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Email overflow at {width}"
                page.close()
            print("PASS: landing and email layouts at 390, 768, 1440px")
        finally:
            browser.close()
            server.shutdown()


if __name__ == "__main__":
    run()
