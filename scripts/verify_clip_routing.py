"""Opt-in smoke check. Never imports the app or reads customer data."""
import json
from datetime import date, timedelta
from pathlib import Path
from app.services import clip

def run():
    if not clip.configured():
        raise RuntimeError("Missing provider")
    from datetime import datetime, timezone
    today = datetime.now(timezone(timedelta(hours=-3))).date()
    result = {}
    real = clip.urlopen
    calls = []
    def counted(req, **kwargs):
        calls.append(req.full_url.split("/")[-1])
        return real(req, **kwargs)

    clip.urlopen = counted
    try:
        def check(name, text, action, audio=None, draft=False):
            calls.clear()
            data = {"ok": False}
            result[name] = data
            try:
                if audio:
                    raw = (Path(__file__).parent / "fixtures" / audio).read_bytes()
                    text = clip.transcribe(raw, "audio/webm")["text"]
                answer = clip.interpret(clip.ClipMessage(text=text, cloud=True), today)
                if name in ("complex_text","complex_audio","simple_audio","desktop_audio","desktop_text","0"):
                    data["sample"] = {"text": text, "intent": answer}
                data["action"] = answer["action"]
                data["cloud"] = answer["cloud"]
                if answer["fallback"]:
                    data["reason"] = answer["fallback_reason"]
                valid = answer["action"] == action and not answer["fallback"]
                if draft:
                    for key, value in {"day": today-timedelta(days=1), "hour":"10:00", "client":"joao",
                                       "payment":"dinheiro"}.items():
                        data[key] = clip.plain(str(answer[key])) == str(value)
                        valid &= data[key]
                    data["service"] = "corte" in clip.plain(answer["service"])
                    valid &= answer["cloud"] and data["service"]
                else:
                    valid &= not answer["cloud"] and "completions" not in calls
                data["ok"] = valid
            except Exception as exc:
                data["error"] = type(exc.__cause__ or exc).__name__
                if exc.__cause__:
                    data["reason"] = clip.provider_failure(exc.__cause__)
            data["voice_calls"] = calls.count("transcriptions")
            data["text_calls"] = calls.count("completions")

        for i,(text,action) in enumerate([
            ("Quantos cortes eu fiz hoje?", "cortes"), ("Quanto faturei essa semana?", "financeiro"),
            ("Qual é o próximo cliente?", "proximo"), ("Quanto recebi no Pix?", "caixa"),
            ("Quais horários estão livres amanhã?", "livres"), ("Minha comissão do mês", "comissao"),
            ("Minha agenda de hoje", "agenda")]):
            check(str(i),text,action)
        check("simple_audio", "", "cortes", "clip-390.webm")
        check("complex_text", "Ontem às 10h fiz um corte de cabelo no João, ele pagou em dinheiro. Registre esse corte.", "registrar", draft=True)
        check("complex_audio", "", "registrar", "clip-complex.webm", True)
        check("desktop_audio", "", "cortes", "clip-1440.webm")
        check("desktop_text", "Ontem às 10h fiz um corte de cabelo no João, ele pagou em dinheiro. Registre esse corte.", "registrar", draft=True)
    finally:
        clip.urlopen = real
    return result


if __name__ == "__main__":
    print(json.dumps(run(), default=str))
