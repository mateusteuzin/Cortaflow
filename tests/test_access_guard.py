"""No hosted services. Optional integration uses a fresh local pgserver cluster."""
import time
from unittest.mock import patch

import pyotp
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import database, main, security
from app.services import access_guard as guard
from scripts.install_access_guard import install


def test_totp_is_single_use():
    seed = pyotp.random_base32()
    code = pyotp.TOTP(seed).at(1800000000)
    with patch.object(guard.time, "time", return_value=1800000000):
        step = guard.step_for(seed, code, -1)
        assert step == 60000000
        assert guard.step_for(seed, code, step) is None
        assert guard.step_for(seed, "short", -1) is None


def test_setup_bound_to_account():
    user = {"id": 7, "auth_version": 3, "email": "synthetic@example.org"}
    with patch.object(guard,"check_password"), patch.object(guard,"one",return_value=None):
        setup = guard.prepare(guard.Password(senha="synthetic"),user)
    assert setup["qr"].startswith("data:image/svg+xml;base64,")
    assert setup["secret"] not in setup["setup"]
    data = guard.Confirm(setup=setup["setup"],code=pyotp.TOTP(setup["secret"]).now())
    with pytest.raises(HTTPException) as exc:
        guard.activate(data,dict(user,id=8))
    assert exc.value.status_code == 403


def test_monitor_does_not_log_private_fields(monkeypatch,caplog):
    monkeypatch.setenv("SHARED_AUTH_LIMITS","1")
    with patch.object(guard, "throttle", return_value=25):
        result = TestClient(main.app).post("/api/auth/login",json={"email":"tester@example.org","senha":"not-a-real-password"})
    assert result.status_code == 429 and result.headers["Retry-After"] == "25"
    assert "request_blocked" in caplog.text
    assert "tester@example.org" not in caplog.text and "not-a-real-password" not in caplog.text


def test_monitor_detects_repeated_denials(caplog):
    with patch.object(guard, "throttle", side_effect=[0, 50]):
        guard.observe_login_failure("synthetic@example.org")
        assert not caplog.text
        guard.observe_login_failure("synthetic@example.org")
        assert "repeated_login_failures" in caplog.text and "synthetic@example.org" not in caplog.text


@pytest.fixture
def local_db(tmp_path, monkeypatch):
    pg = pytest.importorskip("pgserver")
    server = pg.get_server(tmp_path / "temporary", cleanup_mode="delete")
    pool = database.ThreadedConnectionPool(1, 4, server.get_uri())
    monkeypatch.setattr(database, "_pool", pool)
    try:
        with database.db() as cur:
            cur.execute("""
              CREATE TABLE usuarios (id integer PRIMARY KEY,email text,nome text,telefone text,senha_hash text,
                email_verificado boolean, auth_version int, email_login_token_hash text,email_login_expires_at timestamptz);
              CREATE TABLE barbearias (id int,usuario_id int,plano_ativo boolean,subscription_plan text,
                subscription_status text,subscription_current_period_end timestamptz,
                subscription_cancel_at_period_end boolean,data_assinatura date,stripe_customer_id text,stripe_subscription_id text);
              CREATE TABLE barbeiros(id int, barbearia_id int, usuario_id int, ativo boolean);
              CREATE TABLE cadastros_pendentes (id int, usuario_id int, checkout_token_hash text,checkout_token_expires_at timestamptz,
                email_verificado boolean, checkout_login_consumed_at timestamptz, atualizado_em timestamptz,
                stripe_checkout_session_id text,status text,concluido_em timestamptz);
              INSERT INTO usuarios VALUES(1,'tester@example.org','Teste',NULL,%s,true,1);
              INSERT INTO barbearias VALUES (1,1,true,'premium','active');
            """,(security.hash_password("synthetic-setup-01"),))
        connection = pool.getconn()
        try:
            install(connection)
            install(connection)
        finally:
            pool.putconn(connection)
        yield
    finally:
        pool.closeall()
        server.cleanup()


def test_enrollment_challenges_and_recovery(local_db,monkeypatch):
    monkeypatch.setenv("SHARED_AUTH_LIMITS","1")
    main.hits.clear()
    main.auth_hits.clear()
    client = TestClient(main.app)
    password = {"senha":"synthetic-setup-01"}
    def login():
        response = client.post("/api/auth/login",json=dict(password,email="tester@example.org"))
        assert response.status_code == 200
        return response.json()
    def submit(path, data, bearer=None):
        return client.post("/api/auth/2fa/"+path,json=data,
            headers={"Authorization":"Bearer "+bearer} if bearer else {})
    original = login()["access_token"]
    setup = submit("preparar",password,original).json()
    totp = pyotp.TOTP(setup["secret"])
    active = submit("ativar",dict(setup=setup["setup"],code=totp.now()),original).json()
    codes = active["codes"]
    assert len(set(codes)) == 8
    stored = database.one("SELECT seed,recovery FROM cf_guard.factors WHERE user_id=1")
    assert setup["secret"] not in stored["seed"] and codes[0] not in stored["recovery"]
    assert submit("preparar",password,original).status_code == 401
    first = login()
    assert first["two_factor_required"] and "access_token" not in first
    def verify(challenge,code):
        return submit("verificar",dict(challenge=challenge,code=code))
    challenge = first["challenge"]
    assert verify(challenge,"00000X").status_code == 403
    new = verify(challenge,totp.at(int(time.time())+30)).json()
    assert "access_token" in new
    assert verify(challenge,codes[0]).status_code == 403
    assert verify(login()["challenge"],codes[0]).status_code == 200
    attempt = login()["challenge"]
    assert verify(attempt,codes[0]).status_code == 403
    for _ in range(4):
        assert verify(attempt,"00000X").status_code == 403
    assert verify(attempt,codes[1]).status_code == 403
    assert verify(attempt,codes[1]).status_code == 429
    code = "synthetic-confirmation-code-0123456789"
    with database.db() as cur:
        cur.execute("UPDATE usuarios SET email_login_token_hash=%s,email_login_expires_at=now()+interval '1 min'",
                    (guard.digest(code),))
        cur.execute("""INSERT INTO cadastros_pendentes(id,usuario_id,stripe_checkout_session_id,status,concluido_em)
                       VALUES (1,1,'cs_test_synthetic_0123456789','paid',now())""")
    for path,body in [("confirmar-sessao",{"code":code}),("concluir-pagamento",{"session_id":"cs_test_synthetic_0123456789"})]:
        res = client.post("/api/auth/"+path,json=body).json()
        assert res.get("two_factor_required") and "access_token" not in res, path
    assert submit("desativar",dict(password,code=codes[1]),new["access_token"]).status_code == 200
    assert "access_token" in login()
    assert [guard.throttle("example", "local", 2, 60) > 0 for _ in range(3)] == [False,False,True]
