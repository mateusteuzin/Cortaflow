"""Isolated Clip journeys. Browser, synthetic data, real local parser, intercepted writes."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, expect
from app.services.clip import ClipMessage, interpret
import json

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app/static"
BASE = "https://clip.test"
TODAY = datetime.now(timezone(timedelta(hours=-3))).date()


def verify(browser, width, staff=False):
    page = browser.new_page(viewport={"width": width, "height": 810}, service_workers="block")
    page.set_default_timeout(5000)
    errors, writes, calls = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script("""
        localStorage.setItem('token','synthetic');
        localStorage.setItem('cortaflow-theme','light');
        window.SpeechRecognition = class {
          start() {window.dictating = true}
          stop() {window.dictating = false; this.onresult({results:[[{transcript:'Quantos cortes fiz hoje?'}]]});this.onend()}
          abort() {window.dictating = false;this.onend()}
        }
    """)
    people = [{"id": 1, "nome": "Rafael", "ativo": True}, {"id": 2, "nome": "Daniel", "ativo": True}]
    agenda = [{"id": 8, "barbeiro_id": 1, "barbeiro_nome": "Rafael", "cliente_nome": "Lucas",
               "servico": "Degradê", "status": "confirmado", "preco": 35, "duracao_minutos": 30,
               "data_hora": str(TODAY) + "T23:59:00"}]
    fixtures = {
        "/api/painel/contexto": {"perfil": "barbeiro" if staff else "administrador", "nome": "Rafael",
                                 "barbeiro_id": 1 if staff else None, "assinatura": {"active": True}, "clip_cloud": True},
        "/api/painel/resumo": {"total": 210, "cortes": 6, "agendamentos": agenda, "estoque": [], "fidelidade": []},
        "/api/barbearia/perfil": {"nome": "BlackBarber", "slug": "blackbarber"},
        "/api/barbearia/barbeiros": people, "/api/barbeiro/me": people[0],
        "/api/barbeiro/resumo": {"cortes": 4, "faturamento": 140, "comissao": 70},
        "/api/servicos": [{"id": 5, "nome": "Barba", "preco": 20, "duracao_minutos": 20},
                          {"id": 6, "nome": "Corte degradê", "preco": 35, "duracao_minutos": 30}],
        "/api/push/config": {"enabled": False},
        "/api/financeiro/resumo": {"atendimentos": 6, "faturamento_servicos": 210, "faturamento_total": 210,
                                  "comissoes": 105, "lucro_liquido": 95, "despesas_total": 10, "custos_produtos": 0},
        "/api/financeiro/caixa-hoje": {"recebimentos": [{"forma_pagamento": "pix", "preco": 35, "barbeiro_id": 1}],
                                       "pendencias": [], "a_receber": 0},
        "/api/agendamentos": agenda, "/api/agendamentos/horarios-disponiveis": {"horarios": ["10:30","14:00"]},
    }

    def intercept(route):
        req = route.request
        url = urlparse(req.url)
        if not req.url.startswith(BASE + "/"):
            return route.abort()
        path = url.path
        if not path.startswith("/api/"):
            file = STATIC / ("index.html" if path == "/painel" else path.lstrip("/"))
            return route.fulfill(path=file) if file.is_file() else route.abort()
        calls.append(path)
        if path == "/api/clip/interpretar":
            message = ClipMessage(**req.post_data_json)
            assert message.cloud
            message.cloud = False  # No provider call in browser fixtures.
            response = interpret(message, TODAY)
            if message.text == "Agenda do Rafael hoje":
                response.update(fallback=True, fallback_reason="limit")
            return route.fulfill(body=json.dumps(response,default=str),content_type="application/json")
        if path == "/api/clip/transcrever":
            return route.fulfill(json={"text":"Minha agenda de hoje"})
        if req.method != "GET":
            writes.append((path,req.post_data_json))
        return route.fulfill(json=fixtures.get(path, []))

    page.route("**/*", intercept)
    page.goto(BASE + "/painel")
    launcher = page.locator('[data-shortcut="clip"]' if width <= 800 else '#clip-launch')
    launcher.wait_for()
    page.wait_for_timeout(600)
    page.screenshot(path=ROOT / f"artifacts/clip-launch-{width}.png")
    launcher.click()
    page.wait_for_timeout(350)
    page.screenshot(path=ROOT / f"artifacts/clip-chat-{width}.png")
    assert page.evaluate("document.querySelector('#clip-window').getBoundingClientRect().right<=innerWidth")
    assert page.evaluate("document.querySelector('.clip-layout').scrollWidth<=innerWidth")

    def ask(text, check):
        page.fill("#clip-text",text)
        page.click("#clip-send")
        expect(page.locator("#clip-log p").last).to_contain_text(check)
        expect(page.locator("#clip-send")).to_be_enabled()

    ask("Quantos cortes fiz hoje?", "concluídos: 4" if staff else "concluídos: 6")
    ask("Minha agenda de hoje", "Lucas")
    ask("Agenda do Rafael hoje", "Lucas")
    expect(page.locator("#clip-log")).to_contain_text("limite de uso")
    ask("Quanto entrou no Pix hoje?", "35,00")
    ask("Tem horários livres amanhã para degradê?", "14:00")
    if staff:
        assert not any(path == "/api/financeiro/resumo" for path in calls)
    else:
        ask("Quanto faturei essa semana?", "95,00")
        ask("Qual a comissão do Daniel?", "105,00")
        page.select_option("#clip-team","1")
    assert not page.locator("#clip-cloud").count()
    fixtures["/api/painel/contexto"]["clip_cloud"] = False
    page.reload()
    launcher.click()
    page.click("#clip-mic")
    assert page.evaluate("window.dictating")
    page.click("#clip-mic")
    expect(page.locator("#clip-text")).to_have_value("Quantos cortes fiz hoje?")
    page.click("#clip-mic")
    page.click("#clip-close")
    assert not page.evaluate("window.dictating")
    fixtures["/api/painel/contexto"]["clip_cloud"] = True
    page.reload()
    launcher.click()
    if not staff:
        page.select_option("#clip-team","1")
    page.evaluate("""() => {
      Object.defineProperty(navigator,'mediaDevices',{value:{
        getUserMedia: async () => ({getTracks:()=>[{stop:()=>{window.tracksClosed=true}}]})
      }});
      window.MediaRecorder=class {
        static isTypeSupported() {return true}
        start() {this.state='recording';window.tracksClosed=false}
        stop() {
          this.state='inactive';
          this.ondataavailable({data:new Blob(['synthetic audio'])});
          queueMicrotask(()=>this.onstop());
        }
      };
    }""")
    page.fill("#clip-text","")
    page.click("#clip-mic")
    page.wait_for_function("window.tracksClosed === false")
    page.click("#clip-mic")
    expect(page.locator("#clip-text")).to_have_value("Minha agenda de hoje")
    assert page.evaluate("window.tracksClosed")
    page.click("#clip-mic")
    page.wait_for_function("window.tracksClosed === false")
    page.keyboard.press("Escape")
    page.wait_for_function("window.tracksClosed")
    launcher.click()
    assert calls.count("/api/clip/transcrever") == 1
    ask("Ontem fiz um degradê no João às 10h, pago no Pix", "João")
    page.wait_for_timeout(280)
    page.screenshot(path=ROOT / f"artifacts/clip-draft-{width}.png")
    page.click("#clip-log button")
    form = page.locator("#modal-form")
    expect(form.locator('[name="appointment_time"]')).to_have_value("10:00")
    expect(form.locator('[name="servico_id"]')).to_have_value("6")
    expect(form.locator('[name="cliente_nome"]')).to_have_value("João")
    expect(form.locator('[name="forma_pagamento"][value="pix"]')).to_be_checked()
    assert not writes, writes
    page.click("#modal-submit")
    expect(page.locator("#modal")).not_to_be_visible()
    assert len(writes)==1 and writes[0][0]=="/api/agendamentos/realizados", writes
    data = writes[0][1]
    assert data["barbeiro_id"] == 1 and data["servico_id"] == 6 and data["forma_pagamento"] == "pix"
    assert not errors, errors
    print("PASS",width,"profissional" if staff else "titular",flush=True)
    page.close()


if __name__ == "__main__":
    (ROOT / "artifacts").mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        for width in (360,390,768,1024,1440,1920):
            verify(browser, width, width in (390,1024))
        browser.close()
