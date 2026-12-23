"""Per-account authenticator enrollment, one-use challenges and shared request limits."""
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from datetime import datetime, timezone

import pyotp
import qrcode
from qrcode.image.svg import SvgPathImage
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..database import db, one
from ..security import SECRET, authenticated_user, token, verify_password

router = APIRouter(prefix="/api/auth/2fa")


def key(purpose):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=("CortaFlow/v1/" + purpose).encode()).derive(SECRET.encode())


def box(purpose):
    return Fernet(base64.urlsafe_b64encode(key(purpose)))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def fingerprint(value):
    return hmac.digest(key("monitor"), str(value).encode(), "sha256").hex()[:24]


def throttle(scope, identity, limit, seconds):
    # Atomic fixed-duration counter, shared by all Vercel instances.
    bucket = scope + ":" + fingerprint(identity)
    with db() as cur:
        cur.execute("""INSERT INTO cf_guard.limits AS t (bucket,hits,expires_at)
            VALUES (%s,1,now()+%s * interval '1 second')
            ON CONFLICT (bucket) DO UPDATE SET
            hits=CASE WHEN t.expires_at<=now() THEN 1 ELSE t.hits+1 END,
            expires_at=CASE WHEN t.expires_at<=now() THEN excluded.expires_at ELSE t.expires_at END
            RETURNING hits,ceil(extract(epoch FROM expires_at-now())) AS wait""", (bucket, seconds))
        row = cur.fetchone()
        if secrets.randbelow(50) == 0:
            cur.execute("""DELETE FROM cf_guard.limits WHERE bucket IN
                        (SELECT bucket FROM cf_guard.limits WHERE expires_at < now()
                         ORDER BY expires_at LIMIT 300 FOR UPDATE SKIP LOCKED)""")
    return max(1, int(row["wait"])) if row["hits"] > limit else 0


def observe_login_failure(email):
    # Aggregate across IPs without retaining the address or locking out the owner.
    if throttle("denied", email, 4, 600):
        logging.warning("security event=repeated_login_failures subject=%s window_seconds=600", fingerprint(email))


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Password(Form):
    senha: str = Field(min_length=1, max_length=72)


class Confirm(Form):
    setup: str = Field(min_length=1, max_length=1024)
    code: str = Field(min_length=6, max_length=6)


class Verify(Form):
    challenge: str = Field(min_length=43, max_length=43)
    code: str = Field(min_length=6, max_length=30)


class Disable(Password):
    code: str = Field(min_length=6, max_length=30)


def check_password(user, password):
    record = one("SELECT senha_hash FROM usuarios WHERE id=%s AND auth_version=%s",
                 (user["id"], user["auth_version"]))
    if not record or len(password.encode()) > 72 or not verify_password(password, record["senha_hash"]):
        raise HTTPException(403, "Confirme sua senha atual.")


def step_for(seed, code, last):
    if not re.fullmatch("[0-9]{6}", code):
        return None
    totp = pyotp.TOTP(seed)
    now = int(time.time()) // totp.interval
    for step in (now, now - 1, now + 1):
        if step > last and totp.verify(code, for_time=datetime.fromtimestamp(step * totp.interval, timezone.utc)):
            return step
    return None


@router.post("/preparar")
def prepare(data: Password, user=Depends(authenticated_user)):
    check_password(user, data.senha)
    if one("SELECT 1 FROM cf_guard.factors WHERE user_id=%s", (user["id"],)):
        raise HTTPException(409, "A verificação já está ativa.")
    seed = pyotp.random_base32()
    uri = pyotp.TOTP(seed).provisioning_uri(user["email"], issuer_name="CortaFlow")
    qr = qrcode.make(uri, image_factory=SvgPathImage).to_string()
    payload = json.dumps([user["id"], user["auth_version"], seed]).encode()
    return {"qr": "data:image/svg+xml;base64," + base64.b64encode(qr).decode(),
            "secret": seed, "setup": box("setup").encrypt(payload).decode()}


def rotate_version(cur, user):
    cur.execute("""UPDATE usuarios SET auth_version=auth_version+1
                   WHERE id=%s AND auth_version=%s RETURNING auth_version""",
                (user["id"], user["auth_version"]))
    updated = cur.fetchone()
    if not updated:
        raise HTTPException(401, "Entre novamente.")
    return token(user["id"], updated["auth_version"])


@router.post("/ativar")
def activate(data: Confirm, user=Depends(authenticated_user)):
    try:
        uid, version, seed = json.loads(box("setup").decrypt(data.setup.encode(), ttl=300))
    except (InvalidToken, ValueError):
        raise HTTPException(403, "Configuração expirada. Comece novamente.")
    if (uid, version) != (user["id"], user["auth_version"]):
        raise HTTPException(403, "Reinicie a configuração nesta conta.")
    step = step_for(seed, data.code, -1)
    if step is None:
        raise HTTPException(403, "Código inválido. Confira a hora do celular.")
    codes = [secrets.token_hex(8).upper() for _ in range(8)]
    with db() as cur:
        access = rotate_version(cur, user)
        cur.execute("""INSERT INTO cf_guard.factors(user_id,seed,last_step,recovery)
            VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING user_id""",
                    (uid, box("seed").encrypt(seed.encode()).decode(), step, [digest(c) for c in codes]))
        if not cur.fetchone():
            raise HTTPException(409, "Verificação já ativa.")
    return {"access_token": access, "codes": codes}


def issue(user, **meta):
    """Called after a valid password, verified identity or paid registration."""
    version = user.get("auth_version", 1)
    if user.get("has_factor"):
        challenge = secrets.token_urlsafe(32)
        row = one("""UPDATE cf_guard.factors SET challenge=%s, expires_at=now()+interval '3 minutes',
                      challenge_version=%s, attempts=0 WHERE user_id=%s RETURNING user_id""",
                  (digest(challenge), version, user["id"]))
        if not row:
            raise HTTPException(409, "Entre novamente.")
        return {"two_factor_required": True, "challenge": challenge}
    return {"access_token": token(user["id"], version), "token_type": "bearer", "nome": user["nome"], **meta}


def credential(factor, code):
    normalized = code.upper().replace("-", "").strip()
    if re.fullmatch("[0-9A-F]{16}", normalized):
        hashed = digest(normalized)
        if hashed in factor["recovery"]:
            return factor["last_step"], hashed
        return None, None
    try:
        seed = box("seed").decrypt(factor["seed"].encode()).decode()
    except InvalidToken:
        raise HTTPException(503, "Use um código de recuperação para entrar.")
    return step_for(seed, code, factor["last_step"]), None


@router.post("/verificar")
def verify(data: Verify):
    # Consume an attempt even on failure. Never return a session before the second step.
    with db() as cur:
        cur.execute("""SELECT f.*,u.nome,u.auth_version FROM cf_guard.factors f
            JOIN usuarios u ON u.id=f.user_id AND f.challenge_version=u.auth_version
            WHERE f.challenge=%s AND f.expires_at>now() AND f.attempts<5
            AND u.email_verificado FOR UPDATE OF f""", (digest(data.challenge),))
        factor = cur.fetchone()
        if not factor:
            raise HTTPException(403, "Verificação expirada. Entre novamente.")
        step, recovery = credential(factor, data.code)
        if step is None:
            cur.execute("UPDATE cf_guard.factors SET attempts=attempts+1 WHERE user_id=%s",
                        (factor["user_id"],))
        else:
            cur.execute("""UPDATE cf_guard.factors SET last_step=%s, challenge=NULL, expires_at=NULL,
                        recovery=array_remove(recovery,%s::text) WHERE user_id=%s""",
                        (step, recovery, factor["user_id"]))
    if step is None:
        raise HTTPException(403, "Código inválido ou já usado. Aguarde o próximo código.")
    if recovery:
        logging.warning("security event=recovery_code_used subject=%s", fingerprint(factor["user_id"]))
    return {"access_token": token(factor["user_id"], factor["auth_version"]),
            "token_type": "bearer", "nome": factor["nome"]}


@router.post("/desativar")
def disable(data: Disable, user=Depends(authenticated_user)):
    check_password(user, data.senha)
    with db() as cur:
        access = rotate_version(cur, user)
        cur.execute("SELECT * FROM cf_guard.factors WHERE user_id=%s FOR UPDATE", (user["id"],))
        factor = cur.fetchone()
        if not factor or credential(factor, data.code)[0] is None:
            raise HTTPException(403, "Código inválido ou já usado. Aguarde o próximo código.")
        cur.execute("DELETE FROM cf_guard.factors WHERE user_id=%s", (user["id"],))
    logging.warning("security event=factor_disabled subject=%s", fingerprint(user["id"]))
    return {"access_token": access}
