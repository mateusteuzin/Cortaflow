"""Synthetic requests only. No microphone, external account or production writes."""
from datetime import date
import json
from unittest.mock import MagicMock
from urllib.error import URLError

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import main
from app.services import clip

TODAY = date(2026, 12, 22)


@pytest.mark.parametrize("text,action,start,end", [
    ("Quantos cortes fiz hoje?", "cortes", TODAY, TODAY),
    ("Como está a agenda amanhã?", "agenda", date(2026,12,23), date(2026,12,23)),
    ("Qual o próximo cliente?", "proximo", TODAY, TODAY),
    ("Tem vaga quinta para degradê?", "livres", date(2026,12,24), date(2026,12,24)),
    ("Quanto entrou no caixa ontem?", "caixa", date(2026,12,21), date(2026,12,21)),
    ("Quanto faturei essa semana?", "financeiro", date(2026,12,21), date(2026,12,27)),
    ("Qual a comissão do Léo no mês passado?", "comissao", date(2026,11,1), date(2026,11,30)),
    ("Agenda em 02/01/2027", "agenda", date(2027,1,2), date(2027,1,2)),
    ("Apagar a agenda", "ajuda", TODAY, TODAY),
])
def test_local_commands(text, action, start, end):
    result = clip.interpret(clip.ClipMessage(text=text), TODAY)
    assert (result["action"],result["start"],result["end"]) == (action,start,end)


@pytest.mark.parametrize("text,client,hour,payment", [
    ("Fiz um degradê no João às 10h, ele pagou 30 no Pix", "João", "10:00", "pix"),
    ("Cortei o cabelo do Carlos às duas e meia da tarde, não pagou", "Carlos", "14:30", "pendente"),
    ("Atendi a Ana Luiza às 9:30 no cartão", "Ana Luiza", "09:30", "cartao"),
    ("Lançar corte", "", "", ""),
])
def test_only_drafts(text, client, hour, payment):
    i = clip.local_intent(text, TODAY)
    assert (i.action,i.client,i.hour,i.payment) == ("registrar",client,hour,payment)


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY","synthetic-test-only")
    mock = MagicMock()
    monkeypatch.setattr(clip,"urlopen",mock)
    return mock


def test_opt_in_and_structured_intent(provider):
    text = "Me dá o movimento do dia"
    clip.interpret(clip.ClipMessage(text=text), TODAY)
    provider.assert_not_called()
    intent = clip.local_intent("Agenda de hoje", TODAY)
    provider.return_value.__enter__.return_value.read.return_value = json.dumps(
        {"choices":[{"message":{"content":intent.model_dump_json()}}]}).encode()
    assert clip.interpret(clip.ClipMessage(text=text,cloud=True), TODAY)["cloud"]
    req = provider.call_args.args[0]
    payload = json.loads(req.data)
    assert len(payload["messages"]) == 2 and payload["messages"][1]["content"] == text
    assert payload["response_format"]["json_schema"]["strict"]
    assert "tools" not in payload and "synthetic-test-only" not in str(payload)


def test_common_requests_skip_provider_even_with_key(provider):
    for phrase in ("Quantos cortes eu fiz hoje?", "Qual é o próximo cliente?", "Minha agenda amanhã",
                   "Quanto entrou no caixa hoje?", "Quanto faturei esta semana?", "Lançar corte",
                   "Quais horários estão livres amanhã?", "Quanto recebi no Pix?", "Minha comissão do mês"):
        result = clip.interpret(clip.ClipMessage(text=phrase, cloud=True), TODAY)
        assert not result["cloud"] and not result["fallback"], phrase
        assert result["action"] != "ajuda"
    provider.assert_not_called()


def test_fallback_on_quota_or_unrecognized_action(provider):
    message = clip.ClipMessage(text="Quanto faturei com os serviços do Rafael hoje?",cloud=True)
    provider.side_effect = URLError("offline")
    assert clip.interpret(message,TODAY)["fallback"]
    provider.assert_called_once()
    provider.side_effect = None
    provider.return_value.__enter__.return_value.read.return_value = json.dumps(
        {"choices":[{"message":{"content":'{"action":"delete_all"}'}}]}).encode()
    assert clip.interpret(message,TODAY)["action"] == "financeiro"


def test_transcribe_pt_and_limits(provider):
    provider.return_value.__enter__.return_value.read.return_value = b'{"text":"Cortes de hoje"}'
    assert clip.transcribe(b"fake recording","audio/webm") == {"text":"Cortes de hoje"}
    req = provider.call_args.args[0]
    assert req.full_url.endswith("/audio/transcriptions")
    assert b"whisper-large-v3-turbo" in req.data and b"\r\n\r\npt\r\n" in req.data
    for body, mime in [(b"", "audio/wav"), (b"x", "text/plain"), (bytes(clip.MAX_AUDIO+1),"audio/mp4")]:
        with pytest.raises(HTTPException):
            clip.transcribe(body,mime)
    provider.assert_called_once()


@pytest.mark.parametrize("status,reason", [(429,"limit"),(401,"access"),(403,"access"),
                                         (400,"request"),(503,"provider"),(504,"timeout")])
def test_failure_category_without_leaking_details(provider, status, reason, caplog):
    from io import BytesIO
    from urllib.error import HTTPError
    provider.side_effect = HTTPError("https://api.groq.com", status, "sensitive", {}, BytesIO(b"sensitive"))
    result = clip.interpret(clip.ClipMessage(text="Agenda do Rafael", cloud=True), TODAY)
    assert result["fallback"] and result["fallback_reason"] == reason
    assert result["action"] == "agenda" and "sensitive" not in str(result)
    assert reason in caplog.text and "sensitive" not in caplog.text and "Rafael" not in caplog.text
    provider.assert_called_once()


def test_audio_rate_limit(provider):
    from io import BytesIO
    from urllib.error import HTTPError
    provider.side_effect = HTTPError("https://api.groq.com", 429, "Limit", {}, BytesIO())
    with pytest.raises(HTTPException) as exc:
        clip.transcribe(b"fake", "audio/webm")
    assert "Limite de transcrição" in exc.value.detail
    provider.assert_called_once()


def test_retry_invalid_date_without_replaying_model_output(provider):
    intent = clip.local_intent("Agenda", TODAY)
    def reply(day):
        content = intent.model_copy(update={"day": day}).model_dump_json()
        return json.dumps({"choices":[{"message":{"content":content}}]}).encode()
    provider.return_value.__enter__.return_value.read.side_effect = [
        reply("2026-02-31"), reply(TODAY.isoformat()), reply(""), reply("")]
    message = clip.ClipMessage(text="Agenda do Rafael", cloud=True)
    assert clip.interpret(message, TODAY)["cloud"]
    assert b"2026-02-31" not in provider.call_args.args[0].data
    result = clip.interpret(message, TODAY)
    assert result["fallback_reason"] == "format" and not result["cloud"]
    assert provider.call_count == 4


def test_auth_and_mic_scope(provider):
    client = TestClient(main.app)
    assert client.post("/api/clip/interpretar",json={"text":"Agenda","cloud":True}).status_code in (401,403)
    assert client.post("/api/clip/transcrever",content=b"fake").status_code in (401,403)
    assert "microphone=(self)" in client.get("/painel").headers["permissions-policy"]
    assert "microphone=()" in client.get("/").headers["permissions-policy"]
    provider.assert_not_called()


def test_provider_format_error_retries_once_and_validates(monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError
    error = HTTPError("https://api.groq.com", 400, "Bad Request", {},
                      BytesIO(b'{"error":{"code":"json_validate_failed"}}'))
    expected = clip.local_intent("Quanto entrou no caixa hoje?", TODAY)
    second = {"choices": [{"message": {"content": expected.model_dump_json()}}]}
    mock = MagicMock(side_effect=[error, second])
    monkeypatch.setattr(clip, "_groq", mock)
    assert clip.cloud_intent("Quanto entrou no caixa hoje?", TODAY) == expected
    assert [json.loads(call.args[1])["response_format"]["type"] for call in mock.call_args_list] == [
        "json_schema", "json_object"]
    mock.reset_mock()
    mock.side_effect = HTTPError("https://api.groq.com", 429, "Rate limit", {}, BytesIO())
    with pytest.raises(HTTPError):
        clip.cloud_intent("Agenda", TODAY)
    mock.assert_called_once()
