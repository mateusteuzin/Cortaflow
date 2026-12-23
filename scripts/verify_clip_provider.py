"""Opt-in provider smoke test. Only synthetic audio, no account or database operations."""
from datetime import date
from pathlib import Path
from urllib.error import HTTPError

from app.services import clip


def verify(kind, operation):
    try:
        passed = operation()
        print("CLIP-CHECK", kind, "PASS" if passed else "FAIL", flush=True)
        return bool(passed)
    except Exception as exc:
        error = exc.__cause__ or exc
        print("CLIP-CHECK", kind, type(error).__name__, getattr(error, "code", "-"), flush=True)
        if isinstance(error, HTTPError):
            import json
            try:
                code = json.loads(error.read(16000))["error"].get("code")
                if code in {"invalid_api_key","model_not_found","rate_limit_exceeded","json_validate_failed",
                            "model_decommissioned","invalid_request_error","insufficient_quota","model_permission_blocked"}:
                    print("CLIP-CHECK provider", code, flush=True)
            except Exception:
                pass
        return False


def check_audio(width):
    recording = (Path(__file__).parent / "fixtures" / f"clip-{width}.webm").read_bytes()
    text = clip.transcribe(recording, "audio/webm")["text"].lower()
    if "corte" not in text or "hoje" not in text:
        return False
    intent = clip.cloud_intent(text, date.today())
    return intent.action == "cortes" and intent.day == date.today().isoformat()


if __name__ == "__main__":
    if not clip.configured():
        raise SystemExit("CLIP-CHECK no provider configured")
    ok = verify("text", lambda: clip.cloud_intent("Quanto entrou no caixa hoje?", date.today()).action == "caixa")
    ok = verify("agenda", lambda: clip.cloud_intent("Qual é meu próximo cliente?", date.today()).action == "proximo") and ok
    ok = verify("draft", lambda: clip.cloud_intent("Fiz um degradê no João às 9:30 no Pix", date.today()).hour == "09:30") and ok
    for width in (390,1440):
        ok = verify("voice-" + str(width), lambda: check_audio(width)) and ok
    raise SystemExit(0 if ok else 1)
