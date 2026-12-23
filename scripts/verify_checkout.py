"""Isolated checkout checks and visual snapshots. Run python -m scripts.verify_checkout."""
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

from scripts.verify_mobile_pwa import ANDROID, IPHONE, STATIC

ROOT = STATIC.parents[1] / "artifacts" / "checkout"
ORIGIN = "https://checkout.test"
DAY = "2026-12-23"
YESTERDAY = "2026-12-22"
OLD = "2026-11-27"
MANUAL = "/api/agendamentos/realizados"
COMPLETE = "/api/agendamentos/42/concluir"
CORRECT = "/api/agendamentos/42/pagamento"


def shop_route(route, role, record, writes, errors):
    request = route.request
    url = urlparse(request.url)
    if not request.url.startswith(ORIGIN + "/"):
        return route.abort()
    path = url.path
    if not path.startswith("/api/"):
        file = (STATIC / ("index.html" if path == "/painel" else path.lstrip("/"))).resolve()
        if file.is_relative_to(STATIC) and file.is_file():
            return route.fulfill(path=str(file))
        return route.abort()
    if request.method != "GET":
        data = request.post_data_json
        writes.append((request.method, path, data))
        if path == MANUAL:
            return route.fulfill(json={**data, "id": 55, "status": "concluido"})
        if path in (COMPLETE, CORRECT):
            record.update(status="concluido", preco=float(data.get("valor_final", record["preco"])),
                          forma_pagamento=data["forma_pagamento"])
            return route.fulfill(json={"agendamento": record})
        errors.append(f"Unexpected write to {path}")
        return route.abort()

    member = {"id": 3, "nome": "Leonardo", "ativo": True, "comissao_percentual": 50}
    params = parse_qs(url.query)
    week = params.get("inicio", [""])[0] <= DAY <= params.get("fim", [""])[0]
    responses = {
        "/api/config/status": {},
        "/api/painel/contexto": {
            "perfil": role, "nome": "Leonardo", "barbeiro_id": 3 if role == "barbeiro" else None,
            "assinatura": {"active": True, "plan": "premium", "features": ["relatorios", "exportacoes"]}},
        "/api/barbearia/perfil": {"nome": "Barbearia Central", "slug": "teste", "telefone": ""},
        "/api/barbearia/barbeiros": [member],
        "/api/barbeiro/me": member,
        "/api/barbeiro/resumo": {"faturamento": 0, "cortes": 0, "comissao": 0},
        "/api/servicos": [{"id": 7, "nome": "Corte degradê", "preco": 35, "duracao_minutos": 40, "ativo": True},
                          {"id": 8, "nome": "Corte + barba", "preco": 50, "duracao_minutos": 60, "ativo": True}],
        "/api/agendamentos": [record],
        "/api/agendamentos/semana": [record] if week else [],
        "/api/agendamentos/horarios-disponiveis": {"horarios": []},
        "/api/painel/resumo": {"total": 0, "cortes": 0, "estoque": [], "fidelidade": [], "agendamentos": [record]},
        "/api/push/config": {"enabled": False}
    }
    route.fulfill(json=responses.get(path, []))


def verify(browser, width, height, theme, role):
    page = browser.new_page(viewport={"width": width, "height": height}, has_touch=width < 768,
                            is_mobile=width < 768, locale="pt-BR", timezone_id="America/Fortaleza",
                            user_agent=IPHONE if width == 390 else ANDROID if width < 768 else None,
                            service_workers="block", reduced_motion="reduce")
    page.clock.set_fixed_time(datetime.fromisoformat(DAY + "T14:00:00-03:00"))
    record = {"id": 42, "cliente_nome": "Arthur Nascimento", "data_hora": DAY + "T11:00:00",
              "status": "confirmado", "servico": "Corte degradê", "preco": 35,
              "barbeiro_id": 3, "barbeiro_nome": "Leonardo", "servico_id": 7, "duracao_minutos": 40}
    writes, errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", lambda route: shop_route(route, role, record, writes, errors))
    page.set_default_timeout(4000)
    page.add_init_script(f"""localStorage.setItem("token","synthetic");
        localStorage.setItem("cortaflow-theme","{theme}");""")
    page.goto(ORIGIN + "/painel")
    page.wait_for_selector("#dashboard:visible")
    page.evaluate("document.fonts.ready")
    page.locator('[data-shortcut=agenda]' if width < 768 else '[data-view=agenda]').first.click()
    modal = page.locator("#modal")
    entry = page.locator('#agenda .section-heading [data-action="past-cut"]')
    complete = page.locator('#agenda [data-id="42"][data-action=complete]:visible').first
    submit = page.locator("#modal-submit")
    amount = page.locator("#valor-final")
    pix = modal.locator(".payment-option").filter(has_text="Pix")
    day = modal.locator("[name=appointment_date]")
    time = modal.locator("[name=appointment_time]")

    def picture(name):
        target = ROOT / f"{name}-{width}-{theme}-{role}.png"
        page.screenshot(path=str(target), animations="disabled")
        check_layout(name)

    def check_layout(name):
        box = modal.bounding_box()
        assert abs(box["x"] * 2 + box["width"] - width) <= 2, (name, box)
        assert 0 <= box["y"] <= height - box["height"] + 1, (name, box)
        assert page.evaluate("""() => ['html', '#modal', '#modal-form', '#modal-fields'].every(s => {
          const el = document.querySelector(s); return el.scrollWidth <= el.clientWidth + 1;
        })"""), (name, "Horizontal overflow")
        assert submit.evaluate("""button => {
          const {x, y, width, height} = button.getBoundingClientRect();
          return y >= 0 && y + height <= innerHeight && height >= 44 &&
            button.contains(document.elementFromPoint(x + width/2, y + height/2));
        }"""), (name, "Save action hidden or overlapped")

    def press(locator):
        if width < 768:
            locator.tap()
        else:
            locator.click()

    def save(path):
        count = len(writes)
        press(submit)
        modal.wait_for(state="hidden")
        assert len(writes) == count + 1 and writes[-1][:2] == (
            "POST" if path == MANUAL else "PATCH", path), writes
        return writes[-1][2]

    def set_client():
        modal.locator('[name="cliente_nome"]').fill("Rafael Lima")
        time.fill("10:20")

    def value():
        return float(amount.input_value().replace(",", "."))

    complete.wait_for()
    press(complete)
    assert value() == 35
    press(pix)
    for invalid in ("-1", "35,006", ""):
        amount.fill(invalid)
        assert not amount.evaluate("el => el.validity.valid"), invalid
    assert not writes
    amount.fill("32")
    press(modal.locator(".price-reset"))
    assert value() == 35
    amount.fill("30,00")
    amount.blur()
    assert "30,00" in page.inner_text("#payment-destination")
    picture("concluir")
    paid = save(COMPLETE)
    assert paid["forma_pagamento"] == "pix" and paid["valor_final"] == "30.00", paid

    # A price-only change keeps Pix and still needs a reason.
    payment = page.locator('#agenda [data-id="42"][data-action=appointment-payment]:visible').first
    press(payment)
    assert value() == 30
    amount.fill("29,50")
    amount.blur()
    reason = modal.locator("[name=motivo]")
    assert reason.is_visible() and reason.evaluate("el => el.required")
    assert submit.is_disabled() or not reason.evaluate("el => el.validity.valid")
    reason.fill("Desconto informado pelo caixa")
    check_layout("corrigir")
    revised = save(CORRECT)
    assert revised["forma_pagamento"] == "pix" and revised["valor_final"] == "29.50", revised
    assert revised["motivo"] == "Desconto informado pelo caixa"

    press(entry)
    picture("lancar")
    assert day.input_value() == DAY and day.get_attribute("max") == DAY
    assert page.locator("#appointment-suggestions").is_hidden()
    assert value() == 35
    service = modal.locator("select[name=servico_id]")
    service.select_option("8")
    assert value() == 50
    service.select_option("7")
    assert value() == 35
    press(modal.locator("[data-day=yesterday]"))
    assert day.input_value() == YESTERDAY
    set_client()
    amount.fill("30")
    before = len(writes)
    press(submit)
    assert len(writes) == before and "pagamento" in page.inner_text("#modal-error")
    assert pix.evaluate("e => e.getBoundingClientRect().bottom <= document.querySelector('#modal-submit').getBoundingClientRect().top")
    press(pix)
    assert not page.inner_text("#modal-error")
    paid_today = modal.locator("select[name=recebido_hoje]")
    assert paid_today.is_visible() and paid_today.input_value() != "true"
    page.locator("#modal-fields").evaluate("el => el.scrollTop=el.scrollHeight")
    picture("ontem")
    saved = save(MANUAL)
    assert saved["data_hora"] == YESTERDAY + "T10:20", saved
    assert saved.get("recebido_hoje", False) is False and saved["valor_final"] == "30.00", saved
    assert saved["barbeiro_id"] == 3 and saved["forma_pagamento"] == "pix"
    assert page.input_value("#agenda-date") == YESTERDAY
    # Start on yesterday, jump to today, then choose an earlier month.
    press(entry)
    assert day.input_value() == YESTERDAY
    press(modal.locator("[data-day=today]"))
    assert day.input_value() == DAY
    press(modal.locator("[data-day=custom]"))
    day.fill("2026-12-24")
    assert not day.evaluate("el => el.validity.valid") or day.input_value() <= DAY
    press(modal.get_by_text("Agendar horário", exact=True))
    day.fill(OLD)
    press(modal.locator("[data-log-cut]"))
    assert day.input_value() == OLD and page.locator("#appointment-suggestions").is_hidden()
    set_client()
    press(pix)
    paid_today.select_option("true")
    other = save(MANUAL)
    assert other["data_hora"] == OLD + "T10:20" and other["recebido_hoje"] is True, other
    assert "valor_final" not in other and page.input_value("#agenda-date") == OLD
    # A past day is carried from the calendar, and unpaid work never posts to today's cash.
    past = page.locator(f'#agenda [data-action="past-cut"][data-date="{OLD}"]:visible')
    press(past)
    assert day.input_value() == OLD
    set_client()
    press(modal.locator(".payment-option-pending"))
    assert paid_today.is_hidden()
    assert "A receber" in modal.locator(".payment-note").inner_text()
    press(modal.locator("[data-day=today]"))
    time.fill("19:40")
    before = len(writes)
    press(submit)
    assert len(writes) == before and modal.is_visible()
    assert not time.evaluate("el => el.validity.valid") or page.inner_text("#modal-error")
    time.fill("10:20")
    amount.fill("30.25")
    pending = save(MANUAL)
    assert pending["data_hora"] == DAY + "T10:20"
    assert pending["forma_pagamento"] == "pendente" and "recebido_hoje" not in pending
    assert pending["valor_final"] == "30.25" and not errors, (pending, errors)
    page.close()
    print(f"PASS {width} {theme} {role}", flush=True)


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        for w, h in [(360, 760), (390, 844), (1440, 900)]:
            for style in ("dark", "light"):
                verify(b, w, h, style, "barbeiro" if style == "dark" else "administrador")
        b.close()
