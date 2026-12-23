import hashlib, json, logging, os, secrets, time as time_module
from collections import defaultdict, deque
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import quote, urlencode, urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request as UrlRequest, urlopen
from uuid import uuid4
from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from .services import clip, access_guard
from jwt import InvalidTokenError as JWTError
from psycopg2 import IntegrityError, errors
from .database import all_rows, db, one
from .schemas import *
from .security import (
    authenticated_user,
    current_user as panel_user,
    decode_oidc_state,
    hash_password,
    oidc_state,
    owner_user as current_user,
    verify_password,
)
from .services.whatsapp import verify_webhook_signature
from .services.whatsapp_worker import whatsapp_worker
from .services.email import (
    send_account_verification,
    send_appointment_confirmation,
    send_barber_appointment_notification,
    send_barber_invitation,
    send_owner_notification,
    send_password_reset,
    send_subscription_confirmation,
    send_trial_reminder,
)
from .services.storage import StorageConfigurationError, StorageUploadError, image_storage
from .services.slugs import unique_shop_slug
from .services.financial_exports import build_financial_pdf, build_financial_xlsx
from .services.push import push_public_key, send_appointment_push, send_user_test_push
from .runtime import is_vercel, should_run_migrations, should_start_worker
from .services.appointments import (
    AppointmentNotFoundError,
    InvalidAppointmentStatusError,
    PaymentCorrectionReasonError,
    PaymentSchemaRequiredError,
    complete_appointment,
    complete_saved_appointment,
    update_appointment_payment,
)

app = FastAPI(
    title="CortaFlow API",
    version="1.0.0",
    docs_url=None if is_vercel() else "/api/docs",
    redoc_url=None,
    openapi_url=None if is_vercel() else "/api/openapi.json",
)


app.include_router(access_guard.router)


@app.exception_handler(RequestValidationError)
async def validation_error_response(_request: Request, exc: RequestValidationError):
    # The clients use msg. Never echo submitted input or validator contexts.
    details = [{"type": e["type"], "msg": e["msg"]} for e in exc.errors()[:10]]
    return JSONResponse({"detail": details}, status_code=422)


def _cors_origins() -> list[str]:
    production = is_vercel() or os.getenv("ENVIRONMENT", "").strip().lower() in {"prod", "production"}
    configured = os.getenv(
        "ALLOWED_ORIGINS",
        "https://cortaflow.com.br,https://www.cortaflow.com.br,http://localhost:8000,http://127.0.0.1:8000",
    )
    origins = []
    for raw_origin in configured.split(","):
        origin = raw_origin.strip().rstrip("/")
        parsed = urlparse(origin)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
        if (
            origin
            and origin != "*"
            and parsed.netloc
            and parsed.hostname
            and parsed.username is None
            and not (production and parsed.hostname in {"localhost", "127.0.0.1", "::1"})
            and not parsed.path.rstrip("/")
            and not parsed.query
            and not parsed.fragment
            and (parsed.scheme == "https" or local_http)
            and origin not in origins
        ):
            origins.append(origin)
    return origins


origins = _cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Stripe-Signature", "X-Hub-Signature-256"],
)
hits = defaultdict(deque)
auth_hits = defaultdict(deque)
_rate_cleanup_at = 0.0


def _prune_rate_limit_buckets(now: float) -> None:
    global _rate_cleanup_at
    if now - _rate_cleanup_at < 60:
        return
    _rate_cleanup_at = now
    auth_window = max(window for _, window in (*AUTH_RATE_LIMITS.values(), *PUBLIC_RATE_LIMITS.values()))
    for storage, window in ((hits, 60), (auth_hits, auth_window)):
        for key, bucket in list(storage.items()):
            if not bucket or bucket[-1] < now - window:
                del storage[key]


def app_timezone():
    timezone_name = os.getenv("APP_TIMEZONE", "America/Sao_Paulo").strip()
    try:
        return ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone(timedelta(hours=-3))


def local_now() -> datetime:
    """Horário local usado pela agenda pública, sem depender do fuso do servidor."""
    return datetime.now(app_timezone()).replace(tzinfo=None)
AUTH_RATE_LIMITS = {
    "/api/auth/2fa/preparar": (5, 300),
    "/api/auth/2fa/ativar": (8, 300),
    "/api/auth/2fa/verificar": (10, 300),
    "/api/auth/2fa/desativar": (5, 300),
    "/api/auth/register": (5, 600),
    "/api/auth/login": (10, 300),
    "/api/auth/reenviar-confirmacao": (5, 900),
    "/api/auth/esqueci-senha": (5, 900),
    "/api/auth/redefinir-senha": (10, 900),
    "/api/auth/confirmar-sessao": (10, 600),
    "/api/auth/google/iniciar": (20, 600),
    "/api/auth/google/callback": (30, 600),
}
PUBLIC_RATE_LIMITS = {
    ("POST", "/api/clip/interpretar"): (20, 60),
    ("POST", "/api/clip/transcrever"): (6, 60),
    ("POST", "/api/agendamentos"): (30, 60),
    ("POST", "/api/agendamentos/realizados"): (30, 60),
    ("POST", "/api/public/barbearias/*/agendamentos"): (12, 600),
    ("GET", "/api/public/barbearias/*/reservas/*"): (30, 600),
    ("GET", "/api/public/barbearias/*/fidelidade/*"): (30, 600),
    ("GET", "/api/whatsapp/webhook"): (30, 300),
}
static = Path(__file__).parent/'static'
uploads = static/'uploads'
if not is_vercel():
    uploads.mkdir(exist_ok=True)
image_types = {
    'image/jpeg': ('.jpg', (b'\xff\xd8\xff',)),
    'image/png': ('.png', (b'\x89PNG\r\n\x1a\n',)),
    'image/webp': ('.webp', (b'RIFF',)),
}

@app.on_event("startup")
def ensure_current_schema():
    if not should_run_migrations():
        if should_start_worker():
            whatsapp_worker.start()
        return
    with db() as cur:
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS email_verificado BOOLEAN NOT NULL DEFAULT TRUE")
        cur.execute("ALTER TABLE usuarios ALTER COLUMN email_verificado SET DEFAULT FALSE")
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS email_verification_token_hash VARCHAR(64)")
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS email_verification_expires_at TIMESTAMPTZ")
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS email_login_token_hash VARCHAR(64)")
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS email_login_expires_at TIMESTAMPTZ")
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS password_reset_token_hash VARCHAR(64)")
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS password_reset_expires_at TIMESTAMPTZ")
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS auth_version INTEGER NOT NULL DEFAULT 1")
        cur.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS google_subject VARCHAR(255)")
        cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_usuarios_google_subject
            ON usuarios(google_subject) WHERE google_subject IS NOT NULL""")
        cur.execute("""CREATE TABLE IF NOT EXISTS cadastros_pendentes (
            id SERIAL PRIMARY KEY,
            email VARCHAR(160) UNIQUE NOT NULL,
            senha_hash TEXT NOT NULL,
            nome VARCHAR(120) NOT NULL,
            telefone VARCHAR(30),
            barbearia_nome VARCHAR(160) NOT NULL,
            plano VARCHAR(24) NOT NULL,
            email_verificado BOOLEAN NOT NULL DEFAULT FALSE,
            email_verification_token_hash VARCHAR(64),
            email_verification_expires_at TIMESTAMPTZ,
            checkout_token_hash VARCHAR(64),
            checkout_token_expires_at TIMESTAMPTZ,
            stripe_checkout_session_id VARCHAR(160),
            usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
            concluido_em TIMESTAMPTZ,
            criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""")
        cur.execute("""ALTER TABLE cadastros_pendentes
            ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'pending_email'""")
        cur.execute("""ALTER TABLE cadastros_pendentes
            ADD COLUMN IF NOT EXISTS checkout_idempotency_key VARCHAR(64)""")
        cur.execute("ALTER TABLE cadastros_pendentes ADD COLUMN IF NOT EXISTS google_subject VARCHAR(255)")
        cur.execute("ALTER TABLE cadastros_pendentes ADD COLUMN IF NOT EXISTS checkout_login_consumed_at TIMESTAMPTZ")
        cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_cadastros_pendentes_google_subject
            ON cadastros_pendentes(google_subject)
            WHERE google_subject IS NOT NULL AND usuario_id IS NULL""")
        cur.execute("""CREATE INDEX IF NOT EXISTS idx_cadastros_pendentes_status
            ON cadastros_pendentes(status) WHERE usuario_id IS NULL""")
        cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_cadastros_pendentes_checkout_session
            ON cadastros_pendentes(stripe_checkout_session_id)
            WHERE stripe_checkout_session_id IS NOT NULL""")
        cur.execute("""CREATE TABLE IF NOT EXISTS stripe_webhook_events (
            event_id VARCHAR(255) PRIMARY KEY,
            event_type VARCHAR(120) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'processing',
            attempts INTEGER NOT NULL DEFAULT 1,
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            processed_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""")
        cur.execute("""UPDATE cadastros_pendentes SET status=CASE
            WHEN usuario_id IS NOT NULL THEN 'paid'
            WHEN stripe_checkout_session_id IS NOT NULL THEN 'checkout_created'
            WHEN email_verificado THEN 'email_verified'
            ELSE 'pending_email' END
            WHERE status IS NULL OR status NOT IN (
                'pending_email','email_verified','checkout_created','paid',
                'payment_failed','checkout_expired'
            )""")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS logo_url TEXT")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS email_notificacoes VARCHAR(254)")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS notificar_novos_agendamentos BOOLEAN NOT NULL DEFAULT TRUE")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS subscription_plan VARCHAR(24)")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS subscription_status VARCHAR(24) NOT NULL DEFAULT 'active'")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS stripe_customer_id VARCHAR(120)")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS stripe_subscription_id VARCHAR(120)")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS subscription_current_period_end TIMESTAMPTZ")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS subscription_cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE barbearias ADD COLUMN IF NOT EXISTS subscription_confirmation_email_sent_at TIMESTAMPTZ")
        cur.execute("""UPDATE barbearias b SET email_notificacoes=u.email FROM usuarios u
            WHERE b.usuario_id=u.id AND (b.email_notificacoes IS NULL OR b.email_notificacoes='')""")
        cur.execute("ALTER TABLE barbeiros ADD COLUMN IF NOT EXISTS foto_url TEXT")
        cur.execute("ALTER TABLE barbeiros ADD COLUMN IF NOT EXISTS notification_email VARCHAR(254)")
        cur.execute("ALTER TABLE barbeiros ADD COLUMN IF NOT EXISTS whatsapp VARCHAR(30) NOT NULL DEFAULT ''")
        cur.execute("ALTER TABLE barbeiros ADD COLUMN IF NOT EXISTS cargo VARCHAR(80) NOT NULL DEFAULT 'Barbeiro'")
        cur.execute("""ALTER TABLE barbeiros ADD COLUMN IF NOT EXISTS usuario_id INTEGER
            REFERENCES usuarios(id) ON DELETE SET NULL""")
        cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_barbeiros_usuario
            ON barbeiros(usuario_id) WHERE usuario_id IS NOT NULL""")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS observacoes VARCHAR(500) NOT NULL DEFAULT ''")
        cur.execute("""CREATE TABLE IF NOT EXISTS notificacoes_email (
          id BIGSERIAL PRIMARY KEY,
          agendamento_id INTEGER NOT NULL REFERENCES agendamentos(id) ON DELETE CASCADE,
          barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
          barbeiro_id INTEGER REFERENCES barbeiros(id) ON DELETE SET NULL,
          evento VARCHAR(24) NOT NULL CHECK(evento IN ('novo','reagendado','cancelado')),
          event_key VARCHAR(80) NOT NULL,
          destinatario VARCHAR(254) NOT NULL,
          origem_destinatario VARCHAR(20) NOT NULL
            CHECK(origem_destinatario IN ('barbeiro','administrativo')),
          status VARCHAR(20) NOT NULL DEFAULT 'processando'
            CHECK(status IN ('processando','enviado','erro')),
          resend_message_id TEXT,
          erro VARCHAR(500),
          criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          enviado_em TIMESTAMPTZ,
          atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          UNIQUE(agendamento_id,evento,event_key,destinatario))""")
        cur.execute("""CREATE INDEX IF NOT EXISTS idx_notificacoes_email_agendamento
            ON notificacoes_email(agendamento_id,criado_em DESC)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS push_subscriptions (
          id BIGSERIAL PRIMARY KEY,
          barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
          usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
          barbeiro_id INTEGER REFERENCES barbeiros(id) ON DELETE CASCADE,
          endpoint TEXT UNIQUE NOT NULL,
          p256dh VARCHAR(512) NOT NULL,
          auth VARCHAR(256) NOT NULL,
          ativo BOOLEAN NOT NULL DEFAULT TRUE,
          criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          ultimo_envio_em TIMESTAMPTZ)""")
        cur.execute("""CREATE INDEX IF NOT EXISTS idx_push_subscriptions_destino
            ON push_subscriptions(barbearia_id,barbeiro_id) WHERE ativo""")
        cur.execute("ALTER TABLE produtos ADD COLUMN IF NOT EXISTS custo_unitario NUMERIC(10,2) NOT NULL DEFAULT 0")
        cur.execute("ALTER TABLE vendas_produto ADD COLUMN IF NOT EXISTS custo_unitario NUMERIC(10,2) NOT NULL DEFAULT 0")
        cur.execute("""CREATE TABLE IF NOT EXISTS despesas (
          id SERIAL PRIMARY KEY,
          barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
          descricao VARCHAR(160) NOT NULL,
          categoria VARCHAR(30) NOT NULL,
          valor NUMERIC(12,2) NOT NULL CHECK(valor > 0),
          data DATE NOT NULL,
          recorrente BOOLEAN NOT NULL DEFAULT FALSE,
          observacao VARCHAR(500) NOT NULL DEFAULT '',
          criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        cur.execute("""CREATE INDEX IF NOT EXISTS idx_despesas_barbearia_data
          ON despesas(barbearia_id,data DESC)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS servicos (
          id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
          nome VARCHAR(120) NOT NULL, descricao VARCHAR(240),
          duracao_minutos INTEGER NOT NULL DEFAULT 30 CHECK(duracao_minutos BETWEEN 10 AND 480),
          preco NUMERIC(10,2) NOT NULL CHECK(preco >= 0), ativo BOOLEAN DEFAULT TRUE,
          criado_em TIMESTAMPTZ DEFAULT NOW())""")
        cur.execute("ALTER TABLE servicos ADD COLUMN IF NOT EXISTS imagem_url TEXT")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_autorizado BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_enviado BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_enviado_em TIMESTAMPTZ")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_message_id TEXT")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_status VARCHAR(20) NOT NULL DEFAULT 'PENDENTE'")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_erro TEXT")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_tentativas INTEGER NOT NULL DEFAULT 0")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_proxima_tentativa TIMESTAMPTZ DEFAULT NOW()")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS whatsapp_telefone VARCHAR(20)")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS cliente_email VARCHAR(254)")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS email_enviado BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS email_enviado_em TIMESTAMPTZ")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS email_message_id TEXT")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS email_erro TEXT")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS email_dono_enviado BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS email_dono_message_id TEXT")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS email_dono_erro TEXT")
        cur.execute("ALTER TABLE agendamentos ALTER COLUMN cliente_telefone DROP NOT NULL")
        cur.execute("ALTER TABLE fidelidade_cliente ALTER COLUMN cliente_telefone DROP NOT NULL")
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS concluido_em TIMESTAMPTZ")
        cur.execute("""ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS forma_pagamento TEXT
            CHECK (forma_pagamento IN ('pix','dinheiro','cartao'))""")
        cur.execute((Path(__file__).resolve().parents[1] / "sql" / "019_appointment_cash_history.sql").read_text(encoding="utf-8"))
        cur.execute((Path(__file__).resolve().parents[1] / "sql" / "020_pausas_almoco.sql").read_text(encoding="utf-8"))
        cur.execute((Path(__file__).resolve().parents[1] / "sql" / "021_booking_appearance.sql").read_text(encoding="utf-8"))
        cur.execute("ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS atualizado_em TIMESTAMPTZ DEFAULT NOW()")
        cur.execute("""CREATE TABLE IF NOT EXISTS clientes (
          id SERIAL PRIMARY KEY,
          barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
          nome VARCHAR(120) NOT NULL,
          telefone VARCHAR(30) NOT NULL,
          email VARCHAR(254),
          total_visitas INTEGER NOT NULL DEFAULT 0,
          total_gasto NUMERIC(12,2) NOT NULL DEFAULT 0,
          ultima_visita TIMESTAMPTZ,
          ultimo_servico VARCHAR(120),
          faltas INTEGER NOT NULL DEFAULT 0,
          cancelamentos INTEGER NOT NULL DEFAULT 0,
          whatsapp_autorizado BOOLEAN NOT NULL DEFAULT FALSE,
          criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          UNIQUE(barbearia_id,telefone))""")
        cur.execute((Path(__file__).resolve().parents[1] / "sql" / "023_appointment_final_price.sql").read_text(encoding="utf-8"))
        cur.execute("""INSERT INTO clientes(barbearia_id,nome,telefone,email,whatsapp_autorizado)
          SELECT DISTINCT ON (barbearia_id,cliente_telefone)
            barbearia_id,cliente_nome,cliente_telefone,cliente_email,whatsapp_autorizado
          FROM agendamentos
          WHERE cliente_telefone IS NOT NULL AND cliente_telefone<>''
          ORDER BY barbearia_id,cliente_telefone,data_hora DESC
          ON CONFLICT(barbearia_id,telefone) DO NOTHING""")
        cur.execute("ALTER TABLE agendamentos DROP CONSTRAINT IF EXISTS agendamentos_status_check")
        cur.execute("""ALTER TABLE agendamentos ADD CONSTRAINT agendamentos_status_check
          CHECK(status IN ('agendado','confirmado','em_andamento','concluido','realizado','cancelado','nao_compareceu'))""")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_agenda_whatsapp_fila ON agendamentos(whatsapp_status,whatsapp_proxima_tentativa) WHERE whatsapp_autorizado AND NOT whatsapp_enviado")
    if should_start_worker():
        whatsapp_worker.start()

@app.on_event("shutdown")
def stop_workers():
    if should_start_worker():
        whatsapp_worker.stop()


def dispatch_whatsapp(background_tasks: BackgroundTasks | None = None):
    """Executa na resposta serverless ou acorda o worker persistente local."""
    if should_start_worker():
        whatsapp_worker.notify()
    elif background_tasks is not None:
        background_tasks.add_task(whatsapp_worker.process_next)

@app.middleware("http")
async def security_and_rate_limit(request: Request, call_next):
    response = await _rate_limited_response(request, call_next)
    path = request.url.path.rstrip("/")
    if response.status_code == 429 or (path in AUTH_RATE_LIMITS and response.status_code in (401, 403)):
        event = "request_blocked" if response.status_code == 429 else "auth_denied"
        logging.warning("security event=%s scope=%s source=%s status=%s", event,
                        path if path in AUTH_RATE_LIMITS else "general",
                        access_guard.fingerprint(request.state.guard_ip), response.status_code)
    return _with_security_headers(request, response)


async def _rate_limited_response(request: Request, call_next):
    if is_vercel():
        ip = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip() or "unknown"
    else:
        ip = request.client.host if request.client else "unknown"
    request.state.guard_ip = ip
    now = time_module.time()
    _prune_rate_limit_buckets(now)
    bucket = hits[ip]
    while bucket and bucket[0] < now - 60: bucket.popleft()
    if len(bucket) >= 100:
        return JSONResponse(
            {"detail": "Limite de requisições excedido"},
            429,
            headers={"Retry-After": "60"},
        )
    bucket.append(now)
    path = request.url.path.rstrip("/")
    auth_limit = AUTH_RATE_LIMITS.get(path)
    if auth_limit and request.method in {"GET", "POST"}:
        limit, window = auth_limit
        auth_bucket = auth_hits[(ip, path)]
        while auth_bucket and auth_bucket[0] < now - window:
            auth_bucket.popleft()
        if len(auth_bucket) >= limit:
            retry_after = max(1, int(window - (now - auth_bucket[0])))
            return JSONResponse(
                {"detail": "Muitas tentativas. Aguarde antes de tentar novamente."},
                429,
                headers={"Retry-After": str(retry_after)},
            )
        auth_bucket.append(now)
        if is_vercel() or os.getenv("SHARED_AUTH_LIMITS") == "1":
            retry = await run_in_threadpool(access_guard.throttle, path, ip, limit, window)
            if retry:
                return JSONResponse({"detail": "Muitas tentativas. Aguarde antes de tentar novamente."},
                                    429, headers={"Retry-After": str(retry)})
    normalized_path = request.url.path
    if normalized_path.startswith("/api/public/barbearias/"):
        parts = normalized_path.split("/")
        if len(parts) >= 7 and parts[5] in {"reservas", "fidelidade"}:
            normalized_path = f"/api/public/barbearias/*/{parts[5]}/*"
        elif len(parts) >= 6 and parts[5] == "agendamentos":
            normalized_path = "/api/public/barbearias/*/agendamentos"
    public_limit = PUBLIC_RATE_LIMITS.get((request.method, normalized_path))
    if public_limit:
        limit, window = public_limit
        public_bucket = auth_hits[(ip, request.method, normalized_path)]
        while public_bucket and public_bucket[0] < now - window:
            public_bucket.popleft()
        if len(public_bucket) >= limit:
            retry_after = max(1, int(window - (now - public_bucket[0])))
            return JSONResponse(
                {"detail": "Muitas tentativas. Aguarde antes de tentar novamente."},
                429,
                headers={"Retry-After": str(retry_after)},
            )
        public_bucket.append(now)
    return await call_next(request)


def _with_security_headers(request: Request, response: Response):
    sensitive_auth_response = (
        request.url.path in {
            "/api/auth/redefinir-senha",
            "/api/auth/verificar-email",
            "/api/auth/google/callback",
        }
        or any(key in request.query_params for key in (
            "reset_password", "code", "token", "checkout_token", "session_id", "email", "appointment", "state"
        ))
    )
    csp = (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "form-action 'self' https://checkout.stripe.com; "
        "script-src 'self' https://accounts.google.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self' https://accounts.google.com https://oauth2.googleapis.com; "
        "frame-src https://accounts.google.com https://js.stripe.com https://hooks.stripe.com"
    )
    if is_vercel():
        csp += "; upgrade-insecure-requests"
    response.headers.update({
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer" if sensitive_auth_response else "strict-origin-when-cross-origin",
        "Permissions-Policy": "camera=(), microphone=" + ("(self)" if request.url.path == "/painel" else "()") + ", geolocation=()",
        "Content-Security-Policy": csp,
    })
    if sensitive_auth_response or request.url.path.startswith("/api/") or response.status_code >= 400:
        response.headers["Cache-Control"] = "no-store"
    if is_vercel() or request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
    return response

def _env_configured(name: str) -> bool:
    return bool(os.getenv(name, "").strip())


def _stripe_mode() -> str:
    secret = os.getenv("STRIPE_SECRET_KEY", "").strip()
    valid = len(secret) >= 24 and "..." not in secret and not any(char.isspace() for char in secret)
    if valid and secret.startswith("sk_live_"):
        return "live"
    if valid and secret.startswith("sk_test_"):
        return "test"
    return "unconfigured"


def _stripe_secret_diagnostics() -> dict[str, bool]:
    secret = os.getenv("STRIPE_SECRET_KEY", "")
    trimmed = secret.strip()
    return {
        "present": bool(trimmed),
        "supported_prefix": trimmed.startswith(("sk_live_", "sk_test_")),
        "complete_value": bool(trimmed) and len(trimmed) >= 24 and "..." not in trimmed,
        "no_whitespace": bool(trimmed) and not any(char.isspace() for char in trimmed),
    }


def _google_oauth_settings() -> dict | None:
    settings = {
        "client_id": os.getenv("GOOGLE_CLIENT_ID", "").strip(),
        "client_secret": os.getenv("GOOGLE_CLIENT_SECRET", "").strip(),
        "redirect_uri": os.getenv("GOOGLE_REDIRECT_URI", "").strip(),
    }
    if not all(settings.values()):
        return None
    if any("..." in value or "troque" in value.lower() for value in settings.values()):
        return None
    parsed = urlparse(settings["redirect_uri"])
    local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
    if (
        not parsed.netloc
        or parsed.path != "/api/auth/google/callback"
        or parsed.query
        or parsed.fragment
        or (is_vercel() and parsed.scheme != "https")
        or (parsed.scheme != "https" and not local_http)
    ):
        return None
    public_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if public_base:
        public = urlparse(public_base)
        if (parsed.scheme, parsed.netloc) != (public.scheme, public.netloc):
            return None
    return settings


def _configuration_status() -> dict:
    google_client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    google_client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    google_redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
    google_redirect = urlparse(google_redirect_uri)
    google_public_base = urlparse(os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/"))
    google_redirect_valid = (
        bool(google_redirect.netloc)
        and google_redirect.scheme == "https"
        and google_redirect.path == "/api/auth/google/callback"
        and not google_redirect.query
        and not google_redirect.fragment
    )
    google_public_base_matches = (
        not google_public_base.netloc
        or (google_redirect.scheme, google_redirect.netloc)
        == (google_public_base.scheme, google_public_base.netloc)
    )
    webhook_configured = (
        os.getenv("STRIPE_WEBHOOK_SECRET", "").strip().startswith("whsec_")
        and len(os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()) >= 16
        and "..." not in os.getenv("STRIPE_WEBHOOK_SECRET", "")
    )
    stripe_prices = {
        plan: _stripe_price_configured(config)
        for plan, config in STRIPE_PLANS.items()
    }
    whatsapp_access_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    whatsapp_phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    whatsapp_business_account_id = os.getenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "").strip()
    whatsapp_verify_token = os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "").strip()
    whatsapp_app_secret = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    return {
        "stripe": {
            "configured": (
                _stripe_mode() != "unconfigured"
                and webhook_configured
                and all(stripe_prices.values())
            ),
            "live_mode": _stripe_mode() == "live",
            "secret_key_diagnostics": _stripe_secret_diagnostics(),
            "webhook_configured": webhook_configured,
            "prices_configured": stripe_prices,
        },
        "email": {
            "configured": (
                os.getenv("RESEND_API_KEY", "").strip().startswith("re_")
                and _env_configured("EMAIL_FROM")
            ),
        },
        "whatsapp": {
            "configured": bool(
                whatsapp_access_token
                and whatsapp_phone_number_id
                and whatsapp_business_account_id
                and whatsapp_verify_token
                and whatsapp_app_secret
            ),
            "access_token_configured": bool(whatsapp_access_token),
            "phone_number_id_configured": bool(whatsapp_phone_number_id),
            "business_account_id_configured": bool(whatsapp_business_account_id),
            "webhook_verify_token_configured": bool(whatsapp_verify_token),
            "app_secret_configured": bool(whatsapp_app_secret),
        },
        "google_oauth": {
            "configured": _google_oauth_settings() is not None,
            "client_id_configured": bool(google_client_id),
            "client_secret_configured": bool(google_client_secret),
            "redirect_uri_configured": bool(google_redirect_uri),
            "redirect_uri_valid": google_redirect_valid,
            "redirect_scheme_valid": google_redirect.scheme == "https",
            "redirect_host_present": bool(google_redirect.netloc),
            "redirect_path_valid": google_redirect.path == "/api/auth/google/callback",
            "redirect_query_empty": not google_redirect.query,
            "redirect_fragment_empty": not google_redirect.fragment,
            "public_base_matches": google_public_base_matches,
        },
    }


@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version}


@app.get("/api/config/status")
def configuration_status():
    """Expõe somente prontidão operacional; nunca retorna valores de credenciais."""
    return _configuration_status()


GOOGLE_AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_TOKENINFO_ENDPOINT = "https://oauth2.googleapis.com/tokeninfo"
GOOGLE_OIDC_SCOPES = "openid email profile"
GOOGLE_STATE_COOKIE = "cortaflow_oidc_state"

def _google_state_cookie_name(state: str) -> str:
    suffix = hashlib.sha256(state.encode()).hexdigest()[:12]
    return f"{GOOGLE_STATE_COOKIE}_{suffix}"


def _clear_google_state_cookies(response: Response, state: str) -> None:
    response.delete_cookie(_google_state_cookie_name(state), path="/api/auth/google")
    response.delete_cookie(GOOGLE_STATE_COOKIE, path="/api/auth/google")


def _google_json_request(request: UrlRequest) -> dict:
    try:
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, ValueError) as error:
        logging.warning("Google OIDC request failed: %s", type(error).__name__)
        raise HTTPException(502, "Não foi possível validar o acesso com o Google.") from error


@app.get("/api/auth/google/iniciar")
def start_google_oidc(
    mode: str = "login",
    plan: str = "",
):
    settings = _google_oauth_settings()
    if not settings:
        raise HTTPException(503, "Login com Google ainda não está configurado.")
    if mode not in {"login", "register"}:
        raise HTTPException(422, "Modo de acesso Google invalido.")
    if mode == "register" and plan not in STRIPE_PLANS:
        raise HTTPException(422, "Escolha um plano valido para criar sua conta.")
    nonce = secrets.token_urlsafe(32)
    state = oidc_state(nonce, mode=mode, plan=plan)
    query = urlencode({
        "client_id": settings["client_id"],
        "redirect_uri": settings["redirect_uri"],
        "response_type": "code",
        "scope": GOOGLE_OIDC_SCOPES,
        "state": state,
        "nonce": nonce,
        "prompt": "select_account",
    })
    response = RedirectResponse(f"{GOOGLE_AUTHORIZATION_ENDPOINT}?{query}", status_code=302)
    response.set_cookie(
        _google_state_cookie_name(state),
        state,
        max_age=600,
        httponly=True,
        secure=urlparse(settings["redirect_uri"]).scheme == "https",
        samesite="lax",
        path="/api/auth/google",
    )
    return response


@app.get("/api/auth/google/callback")
def google_oidc_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
):
    settings = _google_oauth_settings()
    if not settings:
        raise HTTPException(503, "Login com Google ainda não está configurado.")
    if len(code) > 2048 or len(state) > 4096 or len(error) > 120:
        return RedirectResponse("/?google=sessao_expirada", status_code=303)
    cookie_state = (
        request.cookies.get(_google_state_cookie_name(state), "")
        or request.cookies.get(GOOGLE_STATE_COOKIE, "")
    )
    if not cookie_state or not secrets.compare_digest(cookie_state, state):
        response = RedirectResponse("/?google=sessao_expirada", status_code=303)
        _clear_google_state_cookies(response, state)
        return response
    try:
        state_claims = decode_oidc_state(state)
    except JWTError as error:
        logging.info("Expired or invalid Google OAuth state: %s", type(error).__name__)
        response = RedirectResponse("/?google=sessao_expirada", status_code=303)
        _clear_google_state_cookies(response, state)
        return response
    if error:
        result = "cadastro_cancelado" if state_claims.get("mode") == "register" else "login_cancelado"
        response = RedirectResponse(f"/?google={result}", status_code=303)
        _clear_google_state_cookies(response, state)
        return response
    if len(code) < 8:
        raise HTTPException(400, "Codigo OAuth ausente ou invalido.")
    token_request = UrlRequest(
        GOOGLE_TOKEN_ENDPOINT,
        data=urlencode({
            "code": code,
            "client_id": settings["client_id"],
            "client_secret": settings["client_secret"],
            "redirect_uri": settings["redirect_uri"],
            "grant_type": "authorization_code",
        }).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    token_data = _google_json_request(token_request)
    id_token = str(token_data.get("id_token") or "")
    if not id_token:
        raise HTTPException(502, "O Google não retornou uma identidade válida.")
    identity_request = UrlRequest(
        f"{GOOGLE_TOKENINFO_ENDPOINT}?{urlencode({'id_token': id_token})}",
        headers={"Accept": "application/json"},
    )
    identity = _google_json_request(identity_request)
    try:
        identity_expires_at = int(identity.get("exp") or 0)
    except (TypeError, ValueError):
        identity_expires_at = 0
    valid_identity = all((
        identity.get("iss") in {"https://accounts.google.com", "accounts.google.com"},
        secrets.compare_digest(str(identity.get("aud") or ""), settings["client_id"]),
        secrets.compare_digest(str(identity.get("nonce") or ""), state_claims["nonce"]),
        str(identity.get("email_verified", "")).lower() == "true",
        identity_expires_at > int(time_module.time()),
    ))
    if not valid_identity:
        raise HTTPException(401, "Identidade Google inválida ou expirada.")
    email = str(identity.get("email") or "").strip().lower()
    google_subject = str(identity.get("sub") or "").strip()
    if not email or not google_subject:
        raise HTTPException(401, "O Google nao retornou uma identidade completa.")
    if state_claims.get("mode") == "register":
        plan = str(state_claims.get("plan") or "")
        existing_user = one(
            "SELECT id FROM usuarios WHERE email=%s OR google_subject=%s",
            (email, google_subject),
        )
        if existing_user:
            response = RedirectResponse("/?google=conta_existente", status_code=303)
            _clear_google_state_cookies(response, state)
            return response
        pending_by_subject = one(
            """SELECT id,email FROM cadastros_pendentes
            WHERE google_subject=%s AND usuario_id IS NULL""",
            (google_subject,),
        )
        if pending_by_subject and pending_by_subject["email"] != email:
            raise HTTPException(409, "Esta identidade Google ja esta vinculada a outro cadastro.")
        name = str(identity.get("name") or email.split("@", 1)[0]).strip()[:120]
        business_name = f"Barbearia de {name.split()[0]}"[:160]
        disabled_password = hash_password(secrets.token_urlsafe(32))
        checkout_key = secrets.token_hex(24)
        pending = one(
            """INSERT INTO cadastros_pendentes(
                email,senha_hash,nome,telefone,barbearia_nome,plano,email_verificado,
                google_subject,status,checkout_idempotency_key,atualizado_em)
            VALUES(%s,%s,%s,'',%s,%s,TRUE,%s,'email_verified',%s,NOW())
            ON CONFLICT(email) DO UPDATE SET
                nome=EXCLUDED.nome, plano=EXCLUDED.plano, email_verificado=TRUE,
                google_subject=EXCLUDED.google_subject, status='email_verified',
                email_verification_token_hash=NULL,email_verification_expires_at=NULL,
                checkout_token_hash=NULL,checkout_token_expires_at=NULL,
                stripe_checkout_session_id=NULL,
                checkout_idempotency_key=EXCLUDED.checkout_idempotency_key,
                atualizado_em=NOW()
            WHERE cadastros_pendentes.usuario_id IS NULL
              AND (cadastros_pendentes.google_subject IS NULL
                   OR cadastros_pendentes.google_subject=EXCLUDED.google_subject)
            RETURNING *""",
            (email, disabled_password, name, business_name, plan, google_subject, checkout_key),
        )
        if not pending:
            raise HTTPException(409, "Este e-mail ja esta vinculado a outro cadastro.")
        session = _create_pending_checkout(pending, request)
        response = RedirectResponse(session.url, status_code=303)
        _clear_google_state_cookies(response, state)
        return response
    user = one("""SELECT u.id,u.email,u.nome,b.subscription_plan
        FROM usuarios u
        LEFT JOIN barbearias owned ON owned.usuario_id=u.id
        LEFT JOIN barbeiros staff ON staff.usuario_id=u.id AND staff.ativo
        JOIN barbearias b ON b.id=COALESCE(owned.id,staff.barbearia_id)
        WHERE (u.google_subject=%s OR (u.google_subject IS NULL AND u.email=%s))
          AND u.email_verificado""", (google_subject, email))
    if not user:
        response = RedirectResponse("/?google=conta_nao_encontrada", status_code=303)
        _clear_google_state_cookies(response, state)
        return response
    one("""UPDATE usuarios SET google_subject=COALESCE(google_subject,%s)
        WHERE id=%s RETURNING id""", (google_subject, user["id"]))
    login_code = secrets.token_urlsafe(32)
    login_hash = hashlib.sha256(login_code.encode()).hexdigest()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    one("""UPDATE usuarios SET email_login_token_hash=%s,email_login_expires_at=%s
        WHERE id=%s RETURNING id""", (login_hash, expires_at, user["id"]))
    query = urlencode({
        "email_confirmado": "sucesso",
        "email": user["email"],
        "plan": user["subscription_plan"] or "",
        "code": login_code,
    })
    response = RedirectResponse(f"/?{query}", status_code=303)
    _clear_google_state_cookies(response, state)
    return response


STRIPE_PLANS = {
    "essencial": {
        "name": "CortaFlow Essencial",
        "amount": 2990,
        "price_env": "STRIPE_PRICE_ESSENCIAL",
        "legacy_price_env": "STRIPE_PRICE_30",
    },
    "profissional": {
        "name": "CortaFlow Profissional",
        "amount": 4490,
        "price_env": "STRIPE_PRICE_PROFISSIONAL",
        "legacy_price_env": "STRIPE_PRICE_44_90",
    },
    "premium": {
        "name": "CortaFlow Premium",
        "amount": 6490,
        "price_env": "STRIPE_PRICE_PREMIUM",
        "legacy_price_env": "STRIPE_PRICE_64_90",
    },
}
STRIPE_TRIAL_DAYS = 14

PLAN_RANK = {"essencial": 1, "profissional": 2, "premium": 3}
PLAN_FEATURES = {
    "essencial": {"financeiro_basico"},
    "profissional": {"financeiro_basico", "relatorios", "whatsapp", "fidelidade", "exportacoes"},
    "premium": {"financeiro_basico", "relatorios", "whatsapp", "fidelidade", "exportacoes", "anual", "indicadores", "comparativos"},
}


def require_plan(user: dict, minimum: str, feature: str) -> None:
    current = user.get("subscription_plan") or ""
    if PLAN_RANK.get(current, 0) < PLAN_RANK[minimum]:
        raise HTTPException(
            403,
            f"Este recurso faz parte do plano {STRIPE_PLANS[minimum]['name'].replace('CortaFlow ', '')}.",
        )


def _stripe_price_configured(plan_data: dict) -> bool:
    """Aceita os nomes atuais e os nomes legados já usados em produção."""
    candidates = (
        os.getenv(plan_data["price_env"], "").strip(),
        os.getenv(plan_data["legacy_price_env"], "").strip(),
    )
    return any(
        value.startswith("price_") and len(value) >= 12 and "..." not in value
        for value in candidates
    )

def _public_site_url(request: Request) -> str:
    configured = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    site_url = configured or str(request.base_url).rstrip("/")
    parsed = urlparse(site_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(503, "PUBLIC_BASE_URL possui formato inválido.")
    if is_vercel() and parsed.scheme != "https":
        raise HTTPException(503, "PUBLIC_BASE_URL precisa usar HTTPS em produção.")
    return site_url


def billing_owner(user=Depends(authenticated_user)):
    """Somente o titular pode regularizar uma assinatura, inclusive após o vencimento."""
    if user.get("perfil") != "administrador":
        raise HTTPException(403, "Apenas o administrador pode gerenciar a assinatura.")
    return user


@app.post("/api/billing/checkout")
def create_checkout(data: CheckoutRequest, request: Request, user=Depends(billing_owner)):
    """Inicia o checkout com o preço mensal do catálogo do servidor."""
    plan = data.plan
    stripe = _stripe_client()
    site_url = _public_site_url(request)
    shop = one("""SELECT id,nome,stripe_customer_id,stripe_subscription_id,plano_ativo,subscription_status
        FROM barbearias WHERE id=%s""", (user["barbearia_id"],))
    if shop["plano_ativo"] and shop["stripe_subscription_id"]:
        raise HTTPException(409, "Sua assinatura já está ativa. Use Minha assinatura para alterar o plano.")
    returning = bool(shop["stripe_subscription_id"])
    if returning and (shop["subscription_status"] not in {"canceled", "incomplete_expired"} or not data.reactivate):
        raise HTTPException(402, "Abra Minha assinatura para consultar ou regularizar seu plano.")
    subscription_data = {"metadata": {"plan": plan, "barbearia_id": str(shop["id"])}}
    if not returning:
        subscription_data.update(
            trial_period_days=STRIPE_TRIAL_DAYS,
            trial_settings={"end_behavior": {"missing_payment_method": "cancel"}},
        )
    try:
        customer_id = shop["stripe_customer_id"]
        if not customer_id:
            customer = stripe.Customer.create(
                email=user["email"],
                name=shop["nome"],
                metadata={"barbearia_id": str(shop["id"]), "usuario_id": str(user["id"])},
                idempotency_key=f"shop-customer-{shop['id']}",
            )
            customer_id = customer.id
            one("UPDATE barbearias SET stripe_customer_id=%s WHERE id=%s RETURNING id",
                (customer_id, shop["id"]))
        session = stripe.checkout.Session.create(
            mode="subscription",
            customer=customer_id,
            client_reference_id=str(user["id"]),
            line_items=[_stripe_line_item(plan)],
            success_url=f"{site_url}/painel?checkout=sucesso&session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{site_url}/painel?checkout=cancelado",
            payment_method_collection="if_required",
            allow_promotion_codes=True,
            metadata={"plan": plan, "barbearia_id": str(shop["id"]), "usuario_id": str(user["id"])},
            subscription_data=subscription_data,
        )
    except stripe.error.StripeError as error:
        logging.exception("Stripe checkout error")
        raise HTTPException(502, "Não foi possível abrir o checkout agora.") from error
    return {"url": session.url}

def _stripe_client():
    try:
        import stripe
    except ImportError as error:
        raise HTTPException(503, "Dependência Stripe não instalada no servidor.") from error
    secret = os.getenv("STRIPE_SECRET_KEY", "").strip()
    if _stripe_mode() == "unconfigured":
        raise HTTPException(503, "Stripe ainda não está configurada.")
    stripe.api_key = secret
    return stripe

def _stripe_line_item(plan: str):
    plan_data = STRIPE_PLANS.get(plan)
    if not plan_data:
        raise HTTPException(422, "Plano inválido.")
    # O checkout cria o preço recorrente a partir do catálogo do servidor.
    # A troca de plano usa IDs fixos e validados separadamente.
    return {
        "price_data": {
            "currency": "brl",
            "unit_amount": plan_data["amount"],
            "recurring": {"interval": "month"},
            "product_data": {
                "name": plan_data["name"],
                "metadata": {"plan": plan},
            },
        },
        "quantity": 1,
    }


def _stripe_price_id(plan: str) -> str | None:
    plan_data = STRIPE_PLANS.get(plan)
    if not plan_data:
        raise HTTPException(422, "Plano inválido.")
    for env_name in (plan_data["price_env"], plan_data["legacy_price_env"]):
        value = os.getenv(env_name, "").strip()
        if value.startswith("price_") and len(value) >= 12 and "..." not in value:
            return value
    return None

def _create_pending_checkout(pending, request: Request):
    stripe = _stripe_client()
    plan = pending["plano"]
    site_url = _public_site_url(request)
    idempotency_key = pending.get("checkout_idempotency_key") or secrets.token_hex(24)
    if not pending.get("checkout_idempotency_key"):
        one("""UPDATE cadastros_pendentes SET checkout_idempotency_key=%s,atualizado_em=NOW()
            WHERE id=%s RETURNING id""", (idempotency_key, pending["id"]))
    try:
        session = stripe.checkout.Session.create(
            mode="subscription",
            customer_email=pending["email"],
            client_reference_id=f"pending:{pending['id']}",
            line_items=[_stripe_line_item(plan)],
            success_url=f"{site_url}/?checkout=sucesso&session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{site_url}/?checkout=cancelado",
            payment_method_collection="if_required",
            allow_promotion_codes=True,
            metadata={"plan": plan, "pending_signup_id": str(pending["id"])},
            subscription_data={
                "trial_period_days": STRIPE_TRIAL_DAYS,
                "trial_settings": {"end_behavior": {"missing_payment_method": "cancel"}},
                "metadata": {"plan": plan, "pending_signup_id": str(pending["id"])},
            },
            idempotency_key=f"pending-checkout-{pending['id']}-{idempotency_key}",
        )
    except stripe.error.StripeError as error:
        logging.exception("Stripe pending checkout error")
        raise HTTPException(502, "Não foi possível abrir o checkout agora.") from error
    one("""UPDATE cadastros_pendentes SET stripe_checkout_session_id=%s,
        status='checkout_created',atualizado_em=NOW()
        WHERE id=%s AND usuario_id IS NULL RETURNING id""", (session.id, pending["id"]))
    return session

def _timestamp(value):
    return datetime.fromtimestamp(int(value), tz=timezone.utc) if value else None


def _subscription_period_end_value(subscription):
    if subscription.get("status") == "trialing" and subscription.get("trial_end"):
        return subscription["trial_end"]
    # A partir de Basil, o período pertence ao item da assinatura.
    items = (subscription.get("items") or {}).get("data") or []
    item_end = items[0].get("current_period_end") if len(items) == 1 else None
    return item_end or subscription.get("current_period_end")


def _subscription_period_end(subscription):
    return _timestamp(_subscription_period_end_value(subscription))

def _metadata_shop_id(metadata) -> int:
    try:
        return int((metadata or {}).get("barbearia_id") or 0)
    except (TypeError, ValueError):
        return 0

def _metadata_pending_id(metadata) -> int:
    try:
        return int((metadata or {}).get("pending_signup_id") or 0)
    except (TypeError, ValueError):
        return 0


def _checkout_matches_pending(pending, session, subscription) -> bool:
    metadata = session.get("metadata") or {}
    subscription_status = str(subscription.get("status") or "")
    return all((
        bool(pending.get("email_verificado")),
        str(pending.get("stripe_checkout_session_id") or "") == str(session.get("id") or ""),
        str(session.get("client_reference_id") or "") == f"pending:{pending['id']}",
        session.get("mode") == "subscription",
        session.get("payment_status") in {"paid", "no_payment_required"},
        _metadata_pending_id(metadata) == pending["id"],
        metadata.get("plan") == pending.get("plano"),
        subscription_status in {"active", "trialing"},
    ))


def _verified_subscription_plan(subscription, claimed_plan: str | None = None) -> str:
    items = ((subscription.get("items") or {}).get("data") or [])
    if len(items) != 1:
        raise HTTPException(409, "A assinatura recebida possui itens inválidos.")
    price = items[0].get("price") or {}
    recurring = price.get("recurring") or {}
    matches = [
        plan for plan, config in STRIPE_PLANS.items()
        if price.get("currency") == "brl"
        and price.get("unit_amount") == config["amount"]
        and recurring.get("interval") == "month"
        and recurring.get("interval_count") == 1
        and items[0].get("quantity") == 1
    ]
    if len(matches) != 1 or (claimed_plan and claimed_plan != matches[0]):
        raise HTTPException(409, "Plano ou valor da assinatura não corresponde ao catálogo do servidor.")
    return matches[0]


def _activate_pending_signup(pending_id: int, session, subscription):
    with db() as cur:
        cur.execute("SELECT * FROM cadastros_pendentes WHERE id=%s FOR UPDATE", (pending_id,))
        pending = cur.fetchone()
        if not pending:
            return None
        if not _checkout_matches_pending(pending, session, subscription):
            return None
        verified_plan = _verified_subscription_plan(
            subscription, (session.get("metadata") or {}).get("plan")
        )
        if verified_plan != pending["plano"]:
            return None
        if pending["usuario_id"]:
            cur.execute("""SELECT u.id,u.email,u.nome,b.id barbearia_id
                FROM usuarios u JOIN barbearias b ON b.usuario_id=u.id WHERE u.id=%s""",
                (pending["usuario_id"],))
            return cur.fetchone()
        status = str(subscription.get("status"))
        cur.execute("""INSERT INTO usuarios(
                email,senha_hash,nome,telefone,email_verificado,google_subject)
            VALUES(%s,%s,%s,%s,TRUE,%s) RETURNING id""",
            (pending["email"], pending["senha_hash"], pending["nome"],
             pending["telefone"], pending.get("google_subject")))
        user_id = cur.fetchone()["id"]
        shop_slug = unique_shop_slug(cur, pending["barbearia_nome"])
        cur.execute("""INSERT INTO barbearias(usuario_id,nome,slug,telefone,plano_ativo,
            subscription_status,subscription_plan,stripe_customer_id,stripe_subscription_id,
            subscription_current_period_end,subscription_cancel_at_period_end,data_assinatura)
            VALUES(%s,%s,%s,%s,TRUE,%s,%s,%s,%s,%s,%s,CURRENT_DATE) RETURNING id""",
            (user_id, pending["barbearia_nome"], shop_slug, pending["telefone"], status,
             pending["plano"], session.get("customer"), subscription.get("id"),
             _subscription_period_end(subscription),
             bool(subscription.get("cancel_at_period_end"))))
        shop_id = cur.fetchone()["id"]
        cur.execute("""INSERT INTO horarios_funcionamento(barbearia_id,dia_semana,hora_inicio,hora_fim)
            SELECT %s,d,'09:00','19:00' FROM generate_series(0,5) d""", (shop_id,))
        cur.execute("""INSERT INTO servicos(barbearia_id,nome,descricao,duracao_minutos,preco,imagem_url) VALUES
          (%s,'Corte Degradê','Degradê com acabamento completo',40,30,'/assets/service-degrade.webp'),
          (%s,'Corte Social','Corte clássico com acabamento',30,25,'/assets/service-social.webp'),
          (%s,'Corte + Barba','Corte completo e barba alinhada',60,50,'/assets/service-combo.webp'),
          (%s,'Sobrancelha','Design e acabamento de sobrancelha',15,10,'/assets/service-sobrancelha.webp')""",
          (shop_id, shop_id, shop_id, shop_id))
        cur.execute("""UPDATE cadastros_pendentes SET usuario_id=%s,concluido_em=NOW(),
            checkout_token_hash=NULL,checkout_token_expires_at=NULL,status='paid',atualizado_em=NOW()
            WHERE id=%s""", (user_id, pending_id))
        return {"id": user_id, "email": pending["email"], "nome": pending["nome"], "barbearia_id": shop_id}

def _link_stripe_metadata(stripe, session, subscription, created, plan: str):
    try:
        stripe.Subscription.modify(
            subscription.get("id"),
            metadata={"plan": plan, "barbearia_id": str(created["barbearia_id"])},
        )
        if session.get("customer"):
            stripe.Customer.modify(
                session.get("customer"),
                metadata={"barbearia_id": str(created["barbearia_id"]), "usuario_id": str(created["id"])},
            )
    except stripe.error.StripeError:
        logging.exception("Stripe metadata link failed for shop %s", created["barbearia_id"])

def _save_stripe_subscription(shop_id: int, subscription, plan: str | None = None, *, checkout=False):
    status = str(subscription.get("status") or "inactive")
    active = status in {"active", "trialing"}
    metadata = subscription.get("metadata") or {}
    selected_plan = _verified_subscription_plan(subscription, plan or metadata.get("plan"))
    return one("""UPDATE barbearias SET plano_ativo=%s,subscription_plan=COALESCE(%s,subscription_plan),
        subscription_status=%s,stripe_subscription_id=%s,
        subscription_current_period_end=%s,subscription_cancel_at_period_end=%s,
        data_assinatura=CASE WHEN %s AND (data_assinatura IS NULL OR stripe_subscription_id IS DISTINCT FROM %s)
                             THEN CURRENT_DATE ELSE data_assinatura END
        WHERE id=%s AND (stripe_subscription_id=%s OR
          (%s AND (stripe_subscription_id IS NULL OR stripe_subscription_id=''
                   OR subscription_status IN ('canceled','incomplete_expired'))))
        RETURNING id""",
        (active, selected_plan, status, subscription.get("id"),
         _subscription_period_end(subscription),
         bool(subscription.get("cancel_at_period_end")), active, subscription.get("id"),
         shop_id, subscription.get("id"), checkout and active))

def _send_subscription_email_once(shop_id: int, plan: str | None, subscription, checkout):
    plan_data = STRIPE_PLANS.get(plan or "")
    if not plan_data:
        return
    item = one("""UPDATE barbearias b SET subscription_confirmation_email_sent_at=NOW()
        FROM usuarios u WHERE b.usuario_id=u.id AND b.id=%s
        AND b.subscription_confirmation_email_sent_at IS NULL RETURNING u.email,u.nome""", (shop_id,))
    if not item:
        return
    period_end = _timestamp(_subscription_period_end_value(subscription))
    sent = send_subscription_confirmation(
        item["email"], item["nome"], plan_data["name"], plan_data["amount"],
        period_end.astimezone(app_timezone()) if period_end else None,
        trial=subscription.get("status") == "trialing",
        paid=checkout.get("payment_status") == "paid" and checkout.get("amount_total") != 0,
    )
    if not sent:
        one("""UPDATE barbearias SET subscription_confirmation_email_sent_at=NULL
            WHERE id=%s RETURNING id""", (shop_id,))

@app.get("/api/billing/subscription")
def subscription_details(user=Depends(billing_owner)):
    shop = one("""SELECT subscription_plan,subscription_status,plano_ativo,
        subscription_current_period_end,subscription_cancel_at_period_end,
        stripe_customer_id,stripe_subscription_id,data_assinatura
        FROM barbearias WHERE id=%s""",
        (user["barbearia_id"],))
    return _subscription_payload(shop, bool(shop["stripe_customer_id"] and shop["stripe_subscription_id"]))


def _subscription_payload(shop: dict, managed_by_stripe: bool) -> dict:
    plan = shop["subscription_plan"]
    period_end = shop["subscription_current_period_end"]
    return {
        "active": bool(shop["plano_ativo"]),
        "plan": plan,
        "plan_name": STRIPE_PLANS.get(plan or "", {}).get("name"),
        "status": shop["subscription_status"] or ("active" if shop["plano_ativo"] else "inactive"),
        "current_period_end": period_end,
        "started_at": shop["data_assinatura"],
        "cancel_at_period_end": bool(shop["subscription_cancel_at_period_end"]),
        "managed_by_stripe": managed_by_stripe,
        "billing_data_complete": bool(plan and period_end and managed_by_stripe),
        "features": sorted(PLAN_FEATURES.get(plan or "", set())),
    }

@app.post("/api/billing/confirm")
def confirm_checkout(data: CheckoutSessionRequest, user=Depends(billing_owner)):
    """Apenas consulta o estado persistido pelo webhook; o retorno do navegador não ativa planos."""
    shop = one("""SELECT plano_ativo,subscription_plan,subscription_status
        FROM barbearias WHERE id=%s""", (user["barbearia_id"],))
    if not shop or not shop["plano_ativo"] or shop["subscription_status"] not in {"active", "trialing"}:
        raise HTTPException(409, "A assinatura ainda está sendo processada pelo webhook da Stripe.")
    return {
        "active": True,
        "plan": shop["subscription_plan"],
        "status": shop["subscription_status"],
    }

@app.get("/api/billing/trial-reminder")
def trial_reminder(user=Depends(billing_owner)):
    """Check the owner's trial without returning any Stripe customer or card data."""
    shop = one("""SELECT stripe_customer_id, stripe_subscription_id, subscription_current_period_end
        FROM barbearias WHERE id=%s AND plano_ativo AND subscription_status='trialing'
        AND NOT subscription_cancel_at_period_end""", (user["barbearia_id"],))
    now = datetime.now(timezone.utc)
    if not shop or not shop["stripe_customer_id"] or not shop["stripe_subscription_id"]:
        return {"show": False}
    end = shop["subscription_current_period_end"]
    if not end or not now < end <= now + timedelta(days=3):
        return {"show": False}
    trial_end = _unfunded_trial_end(shop)
    return {"show": bool(trial_end and now < trial_end <= now + timedelta(days=3))}


def _unfunded_trial_end(shop: dict) -> datetime | None:
    """Use the live subscription and its matching customer for both reminder channels."""
    stripe = _stripe_client()
    try:
        sub = stripe.Subscription.retrieve(shop["stripe_subscription_id"], expand=["customer"])
    except stripe.error.StripeError as error:
        raise HTTPException(502, "Não foi possível consultar a forma de pagamento.") from error
    customer = sub.get("customer") or {}
    if not isinstance(customer, dict) or customer.get("id") != shop["stripe_customer_id"]:
        return None
    has_payment = (sub.get("default_payment_method") or sub.get("default_source")
                   or (customer.get("invoice_settings") or {}).get("default_payment_method")
                   or customer.get("default_source"))
    if (sub.get("status") != "trialing" or has_payment or customer.get("deleted")
            or sub.get("cancel_at_period_end") or sub.get("cancel_at")):
        return None
    return _timestamp(sub.get("trial_end"))


@app.post("/api/billing/portal")
def billing_portal(request: Request, user=Depends(billing_owner), update_card: bool = False):
    stripe = _stripe_client()
    shop = one("SELECT stripe_customer_id FROM barbearias WHERE id=%s", (user["barbearia_id"],))
    if not shop["stripe_customer_id"]:
        raise HTTPException(422, "Conclua sua primeira assinatura antes de gerenciá-la.")
    return_url = f"{_public_site_url(request)}/painel"
    options = {"customer": shop["stripe_customer_id"], "return_url": return_url}
    if update_card:
        options["flow_data"] = {
            "type": "payment_method_update",
            "after_completion": {"type": "redirect", "redirect": {"return_url": return_url}},
        }
    try:
        session = stripe.billing_portal.Session.create(**options)
    except stripe.error.StripeError as error:
        raise HTTPException(502, "Não foi possível abrir o portal da assinatura.") from error
    return {"url": session.url}


@app.post("/api/billing/change-plan")
def change_plan(data: CheckoutRequest, user=Depends(current_user)):
    """Troca o preço da assinatura existente sem abrir um novo checkout."""
    stripe = _stripe_client()
    price_id = _stripe_price_id(data.plan)
    if not price_id:
        raise HTTPException(503, "O preço do plano ainda não está configurado na Stripe.")
    shop = one("""SELECT id,stripe_subscription_id,subscription_plan
        FROM barbearias WHERE id=%s""", (user["barbearia_id"],))
    if not shop or not shop["stripe_subscription_id"]:
        raise HTTPException(422, "Conclua sua primeira assinatura antes de trocar de plano.")
    if shop["subscription_plan"] == data.plan:
        raise HTTPException(409, "Este já é o seu plano atual.")
    try:
        current = stripe.Subscription.retrieve(shop["stripe_subscription_id"])
        items = ((current.get("items") or {}).get("data") or [])
        if len(items) != 1 or not items[0].get("id"):
            raise HTTPException(409, "A assinatura não possui um item válido para alteração.")
        updated = stripe.Subscription.modify(
            shop["stripe_subscription_id"],
            cancel_at_period_end=False,
            items=[{"id": items[0]["id"], "price": price_id, "quantity": 1}],
            proration_behavior="create_prorations",
            metadata={"plan": data.plan, "barbearia_id": str(shop["id"])},
        )
        _save_stripe_subscription(shop["id"], updated, data.plan)
    except stripe.error.StripeError as error:
        logging.exception("Stripe plan change error")
        raise HTTPException(502, "Não foi possível trocar o plano agora.") from error
    return {"ok": True, "plan": data.plan}


@app.post("/api/billing/cancel")
def cancel_subscription(user=Depends(current_user)):
    """Agenda o cancelamento no fim do período já pago, mantendo o acesso até lá."""
    stripe = _stripe_client()
    shop = one("""SELECT id,stripe_subscription_id
        FROM barbearias WHERE id=%s""", (user["barbearia_id"],))
    if not shop:
        raise HTTPException(404, "Barbearia não encontrada.")
    if not shop["stripe_subscription_id"]:
        one("""UPDATE barbearias SET plano_ativo=FALSE,subscription_plan=NULL,
            subscription_status='inactive',subscription_cancel_at_period_end=FALSE
            WHERE id=%s RETURNING id""", (shop["id"],))
        return {"ok": True, "active": False, "cancel_at_period_end": False}
    try:
        updated = stripe.Subscription.modify(
            shop["stripe_subscription_id"], cancel_at_period_end=True,
        )
        _save_stripe_subscription(shop["id"], updated)
    except stripe.error.StripeError as error:
        logging.exception("Stripe subscription cancellation error")
        raise HTTPException(502, "Não foi possível cancelar a assinatura agora.") from error
    return {"ok": True, "cancel_at_period_end": True}


def _claim_stripe_event(event_id: str, event_type: str) -> bool:
    with db() as cur:
        cur.execute("""INSERT INTO stripe_webhook_events(event_id,event_type)
            VALUES(%s,%s)
            ON CONFLICT(event_id) DO UPDATE SET
                status='processing',attempts=stripe_webhook_events.attempts+1,
                last_error=NULL,updated_at=NOW()
            WHERE stripe_webhook_events.status='failed'
               OR (stripe_webhook_events.status='processing'
                   AND stripe_webhook_events.updated_at < NOW() - INTERVAL '5 minutes')
            RETURNING event_id""", (event_id, event_type))
        return cur.fetchone() is not None


def _finish_stripe_event(event_id: str) -> None:
    one("""UPDATE stripe_webhook_events SET status='completed',processed_at=NOW(),
        last_error=NULL,updated_at=NOW() WHERE event_id=%s RETURNING event_id""", (event_id,))


def _fail_stripe_event(event_id: str, error: Exception) -> None:
    error_name = type(error).__name__[:120]
    one("""UPDATE stripe_webhook_events SET status='failed',last_error=%s,
        updated_at=NOW() WHERE event_id=%s RETURNING event_id""", (error_name, event_id))


def _process_stripe_event(stripe, event_type: str, obj) -> None:
    if event_type in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
        if obj.get("mode") != "subscription":
            return
        if obj.get("payment_status") not in {"paid", "no_payment_required"}:
            return
        metadata = obj.get("metadata") or {}
        pending_id = _metadata_pending_id(metadata)
        shop_id = _metadata_shop_id(metadata)
        subscription_id = obj.get("subscription")
        if pending_id and subscription_id:
            subscription = stripe.Subscription.retrieve(subscription_id)
            created = _activate_pending_signup(pending_id, obj, subscription)
            if created:
                _link_stripe_metadata(stripe, obj, subscription, created, metadata.get("plan", ""))
                _send_subscription_email_once(
                    created["barbearia_id"], metadata.get("plan"),
                    subscription, obj,
                )
        elif shop_id and subscription_id:
            subscription = stripe.Subscription.retrieve(subscription_id)
            if _save_stripe_subscription(shop_id, subscription, metadata.get("plan"), checkout=True):
                _send_subscription_email_once(
                    shop_id, metadata.get("plan"), subscription, obj
                )
    elif event_type in {
        "checkout.session.expired",
        "checkout.session.async_payment_failed",
    }:
        pending_id = _metadata_pending_id(obj.get("metadata") or {})
        if pending_id:
            status = (
                "checkout_expired"
                if event_type == "checkout.session.expired"
                else "payment_failed"
            )
            one("""UPDATE cadastros_pendentes SET status=%s,atualizado_em=NOW()
                WHERE id=%s AND usuario_id IS NULL
                AND stripe_checkout_session_id=%s RETURNING id""",
                (status, pending_id, obj.get("id")))
    elif event_type in {
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
        "customer.subscription.paused",
        "customer.subscription.resumed",
    }:
        metadata = obj.get("metadata") or {}
        shop_id = _metadata_shop_id(metadata)
        if not shop_id:
            shop = one(
                "SELECT id FROM barbearias WHERE stripe_subscription_id=%s",
                (obj.get("id"),),
            )
            shop_id = shop["id"] if shop else 0
        if shop_id:
            _save_stripe_subscription(shop_id, obj)
    elif event_type in {"invoice.payment_failed", "invoice.payment_succeeded", "invoice.paid"}:
        details = (obj.get("parent") or {}).get("subscription_details") or {}
        subscription_id = details.get("subscription") or obj.get("subscription")
        if isinstance(subscription_id, dict):
            subscription_id = subscription_id.get("id")
        if not subscription_id:
            return  # Uma fatura avulsa não determina o acesso à barbearia.
        shop = one("SELECT id FROM barbearias WHERE stripe_subscription_id=%s", (subscription_id,))
        if shop:
            subscription = stripe.Subscription.retrieve(subscription_id)
            _save_stripe_subscription(shop["id"], subscription)


@app.post("/api/billing/webhook")
async def stripe_webhook(request: Request):
    stripe = _stripe_client()
    webhook_secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    if (
        not webhook_secret
        or not webhook_secret.startswith("whsec_")
        or len(webhook_secret) < 16
        or "..." in webhook_secret
    ):
        raise HTTPException(503, "Webhook da Stripe não configurado.")
    payload = await request.body()
    try:
        event = stripe.Webhook.construct_event(
            payload, request.headers.get("stripe-signature", ""), webhook_secret)
    except (ValueError, stripe.error.SignatureVerificationError) as error:
        raise HTTPException(400, "Assinatura do webhook inválida.") from error
    event_id = str(event.get("id") or "")
    event_type = str(event.get("type") or "")
    if not event_id.startswith("evt_") or not event_type:
        raise HTTPException(400, "Evento Stripe inválido.")
    if not _claim_stripe_event(event_id, event_type):
        return {"received": True, "duplicate": True}
    try:
        _process_stripe_event(stripe, event_type, event["data"]["object"])
    except Exception as error:
        _fail_stripe_event(event_id, error)
        if isinstance(error, HTTPException):
            raise
        logging.exception("Stripe webhook processing failed event_id=%s type=%s", event_id, event_type)
        raise HTTPException(502, "Falha temporária ao processar evento Stripe.") from error
    _finish_stripe_event(event_id)
    return {"received": True}

@app.post("/api/uploads/imagem", status_code=201)
async def upload_image(arquivo: UploadFile = File(...), user=Depends(panel_user)):
    image_type = image_types.get(arquivo.content_type or '')
    if not image_type:
        raise HTTPException(415, "Use uma imagem JPG, PNG ou WebP")
    content = await arquivo.read(5 * 1024 * 1024 + 1)
    await arquivo.close()
    if not content:
        raise HTTPException(400, "A imagem enviada está vazia")
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, "A imagem deve ter no máximo 5 MB")
    extension, signatures = image_type
    valid_signature = any(content.startswith(signature) for signature in signatures)
    if arquivo.content_type == 'image/webp':
        valid_signature = valid_signature and len(content) >= 12 and content[8:12] == b'WEBP'
    if not valid_signature:
        raise HTTPException(400, "O arquivo não contém uma imagem válida")
    filename = f"{user['barbearia_id']}-{uuid4().hex}{extension}"
    try:
        stored = image_storage.upload(
            content=content,
            content_type=arquivo.content_type,
            object_path=f"barbearias/{user['barbearia_id']}/{filename}",
            local_directory=uploads,
        )
    except StorageConfigurationError as error:
        logging.warning("Image storage configuration error: %s", type(error).__name__)
        raise HTTPException(503, "O armazenamento de imagens não está disponível agora.") from error
    except StorageUploadError as error:
        logging.warning("Image storage upload error: %s", type(error).__name__)
        raise HTTPException(502, "Não foi possível salvar a imagem agora.") from error
    return {"url": stored.public_url}

def _new_secure_token(ttl: timedelta) -> tuple[str, str, datetime]:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    return raw_token, token_hash, datetime.now(timezone.utc) + ttl


def _new_email_verification() -> tuple[str, str, datetime]:
    return _new_secure_token(timedelta(hours=24))


def _new_password_reset() -> tuple[str, str, datetime]:
    return _new_secure_token(timedelta(minutes=30))


@app.post("/api/auth/register", status_code=201)
def register(data: Register):
    if one("SELECT id FROM usuarios WHERE email=%s", (data.email.lower(),)):
        raise HTTPException(409, "Este e-mail já possui uma conta. Entre com sua senha para continuar.")
    raw_token, token_hash, expires_at = _new_email_verification()
    existing_pending = one("""SELECT id,email,nome,plano FROM cadastros_pendentes
        WHERE email=%s AND usuario_id IS NULL""", (data.email.lower(),))
    if existing_pending:
        one("""UPDATE cadastros_pendentes SET email_verificado=FALSE,
            email_verification_token_hash=%s,email_verification_expires_at=%s,
            checkout_token_hash=NULL,checkout_token_expires_at=NULL,
            status=CASE WHEN stripe_checkout_session_id IS NULL
                THEN 'pending_email' ELSE status END,atualizado_em=NOW()
            WHERE id=%s RETURNING id""", (token_hash, expires_at, existing_pending["id"]))
        sent = send_account_verification(
            existing_pending["email"], existing_pending["nome"], raw_token)
        return {
            "requires_email_verification": True,
            "email_sent": sent,
            "existing_pending_account": True,
            "plan": existing_pending["plano"],
            "message": "Seu cadastro ainda aguarda pagamento. Enviamos um novo link seguro.",
        }
    pending = one("""INSERT INTO cadastros_pendentes(
        email,senha_hash,nome,telefone,barbearia_nome,plano,email_verificado,
        email_verification_token_hash,email_verification_expires_at,status,atualizado_em)
        VALUES(%s,%s,%s,%s,%s,%s,FALSE,%s,%s,'pending_email',NOW()) RETURNING id""",
        (data.email.lower(), hash_password(data.senha), data.nome, data.telefone,
         data.barbearia_nome, data.plano, token_hash, expires_at))
    if not pending:
        raise HTTPException(409, "Este e-mail já concluiu um cadastro. Entre com sua senha.")
    sent = send_account_verification(data.email.lower(), data.nome, raw_token)
    return {
        "requires_email_verification": True,
        "email_sent": sent,
        "plan": data.plano,
        "message": "Enviamos um link de confirmação para seu Gmail."
            if sent else "Cadastro iniciado. Use reenviar para confirmar seu e-mail.",
    }

@app.post("/api/auth/login")
def login(data: Login):
    user=one("""SELECT u.*,b.plano_ativo,b.subscription_plan,b.subscription_status,
        EXISTS(SELECT 1 FROM cf_guard.factors WHERE user_id=u.id) AS has_factor,
        CASE WHEN owned.id IS NOT NULL THEN 'administrador' ELSE 'barbeiro' END perfil,
        CASE WHEN owned.id IS NULL THEN staff.id ELSE NULL END barbeiro_id
        FROM usuarios u
        LEFT JOIN barbearias owned ON owned.usuario_id=u.id
        LEFT JOIN barbeiros staff ON staff.usuario_id=u.id AND staff.ativo
        JOIN barbearias b ON b.id=COALESCE(owned.id,staff.barbearia_id)
        WHERE u.email=%s
        ORDER BY (owned.id IS NOT NULL) DESC LIMIT 1""",(data.email.lower(),))
    if not user or not verify_password(data.senha,user["senha_hash"]):
        if is_vercel() or os.getenv("SHARED_AUTH_LIMITS") == "1":
            access_guard.observe_login_failure(data.email.lower())
        raise HTTPException(401,"E-mail ou senha inválidos")
    if not user.get("email_verificado"):
        raise HTTPException(403,"Confirme seu e-mail antes de entrar. Confira também a caixa de spam.")
    return access_guard.issue(user, subscription_required=not bool(user["plano_ativo"]),
        subscription_plan=user["subscription_plan"], subscription_status=user["subscription_status"],
        perfil=user["perfil"], barbeiro_id=user.get("barbeiro_id"))


@app.post("/api/auth/logout")
def logout(user=Depends(authenticated_user)):
    revoked = one("""UPDATE usuarios SET auth_version=auth_version+1
        WHERE id=%s RETURNING id""", (user["id"],))
    if not revoked:
        raise HTTPException(401, "Sessão inválida.")
    return {"ok": True}


@app.get("/api/auth/contexto")
def access_context(user=Depends(panel_user)):
    return {
        "id": user["id"], "nome": user["nome"], "email": user["email"],
        "perfil": user["perfil"], "barbearia_id": user["barbearia_id"],
        "barbeiro_id": user.get("barbeiro_id"),
    }


@app.get("/api/painel/contexto")
def panel_context(user=Depends(authenticated_user)):
    context = access_context(user)
    context["clip_cloud"] = clip.configured()
    context["two_factor_enabled"] = bool(user.get("has_factor"))
    if user["perfil"] == "barbeiro":
        if not user["plano_ativo"]:
            raise HTTPException(402, "Escolha uma assinatura para liberar o painel")
    else:
        context["assinatura"] = _subscription_payload(user, user["managed_by_stripe"])
    return context


@app.post("/api/clip/interpretar")
def clip_interpret(message: clip.ClipMessage, user=Depends(panel_user)):
    return clip.interpret(message, local_now().date())


@app.post("/api/clip/transcrever")
async def clip_transcribe(request: Request, user=Depends(panel_user)):
    mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if mime not in clip.AUDIO_TYPES:
        raise HTTPException(415, "Formato de áudio não aceito.")
    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > clip.MAX_AUDIO:
            raise HTTPException(413, "O áudio ultrapassou 3 MB.")
        audio.extend(chunk)
    return await run_in_threadpool(clip.transcribe, bytes(audio), mime)


@app.get("/api/painel/resumo")
def panel_summary(data: date, user=Depends(current_user)):
    inicio = datetime.combine(data, time.min)
    fim = inicio + timedelta(days=1)
    shop_id = user["barbearia_id"]
    can_view_loyalty = "fidelidade" in PLAN_FEATURES.get(user["subscription_plan"] or "", set())
    return one("""WITH agenda AS (
        SELECT a.*, b.nome AS barbeiro_nome
        FROM agendamentos a JOIN barbeiros b ON b.id=a.barbeiro_id
        WHERE a.barbearia_id=%s AND a.data_hora>=%s AND a.data_hora<%s
    )
    SELECT
        (SELECT COALESCE(SUM(preco),0) FROM agenda WHERE status IN ('concluido','realizado')) AS total,
        (SELECT COUNT(*) FROM agenda WHERE status IN ('concluido','realizado')) AS cortes,
        (SELECT COALESCE(json_agg(agenda ORDER BY data_hora),'[]'::json) FROM agenda) AS agendamentos,
        (SELECT COALESCE(json_agg(baixo_estoque ORDER BY nome),'[]'::json) FROM (
            SELECT nome,quantidade_estoque FROM produtos
            WHERE barbearia_id=%s AND quantidade_estoque<=3 ORDER BY nome LIMIT 2
        ) baixo_estoque) AS estoque,
        (SELECT COALESCE(json_agg(proximos ORDER BY total_cortes DESC),'[]'::json) FROM (
            SELECT cliente_nome,cliente_telefone,total_cortes,10-(total_cortes%%10) AS cortes_para_premio
            FROM fidelidade_cliente
            WHERE %s AND barbearia_id=%s AND 10-(total_cortes%%10)<=2
            ORDER BY total_cortes DESC LIMIT 2
        ) proximos) AS fidelidade""", (shop_id, inicio, fim, shop_id, can_view_loyalty, shop_id))


@app.get("/api/push/config")
def push_config(user=Depends(panel_user)):
    public_key = push_public_key()
    active = one(
        """SELECT EXISTS(SELECT 1 FROM push_subscriptions
        WHERE usuario_id=%s AND barbearia_id=%s AND ativo) ativo""",
        (user["id"], user["barbearia_id"]),
    )
    return {
        "enabled": bool(public_key),
        "public_key": public_key,
        "subscribed": bool(active and active["ativo"]),
    }


@app.post("/api/push/subscriptions", status_code=201)
def subscribe_push(data: PushSubscription, user=Depends(panel_user)):
    if not push_public_key():
        raise HTTPException(503, "Notificações no celular ainda não foram configuradas")
    return one(
        """INSERT INTO push_subscriptions(
          barbearia_id,usuario_id,barbeiro_id,endpoint,p256dh,auth,ativo)
        VALUES(%s,%s,%s,%s,%s,%s,TRUE)
        ON CONFLICT(endpoint) DO UPDATE SET
          barbearia_id=EXCLUDED.barbearia_id,
          usuario_id=EXCLUDED.usuario_id,
          barbeiro_id=EXCLUDED.barbeiro_id,
          p256dh=EXCLUDED.p256dh,
          auth=EXCLUDED.auth,
          ativo=TRUE,
          atualizado_em=NOW()
        RETURNING id,ativo""",
        (
            user["barbearia_id"], user["id"], user.get("barbeiro_id"),
            data.endpoint, data.keys.p256dh, data.keys.auth,
        ),
    )


@app.delete("/api/push/subscriptions")
def unsubscribe_push(data: PushSubscription, user=Depends(panel_user)):
    one(
        """UPDATE push_subscriptions SET ativo=FALSE,atualizado_em=NOW()
        WHERE endpoint=%s AND usuario_id=%s AND barbearia_id=%s RETURNING id""",
        (data.endpoint, user["id"], user["barbearia_id"]),
    )
    return {"ok": True}


@app.post("/api/push/test")
def test_push(user=Depends(panel_user)):
    sent = send_user_test_push(user["id"], user["barbearia_id"])
    if not sent:
        raise HTTPException(409, "Nenhum aparelho ativo recebeu a notificação de teste")
    return {"ok": True, "sent": sent}


@app.post("/api/auth/reenviar-confirmacao")
def resend_email_verification(data: ResendVerification):
    pending = one("""SELECT id,email,nome,email_verificado FROM cadastros_pendentes
        WHERE email=%s AND usuario_id IS NULL""", (data.email.lower(),))
    if pending and not pending["email_verificado"]:
        raw_token, token_hash, expires_at = _new_email_verification()
        one("""UPDATE cadastros_pendentes SET email_verification_token_hash=%s,
            email_verification_expires_at=%s,
            status=CASE WHEN stripe_checkout_session_id IS NULL
                THEN 'pending_email' ELSE status END,atualizado_em=NOW()
            WHERE id=%s RETURNING id""", (token_hash, expires_at, pending["id"]))
        send_account_verification(pending["email"], pending["nome"], raw_token)
    else:
        user = one("SELECT id,email,nome,email_verificado FROM usuarios WHERE email=%s", (data.email.lower(),))
        if user and not user["email_verificado"]:
            raw_token, token_hash, expires_at = _new_email_verification()
            one("""UPDATE usuarios SET email_verification_token_hash=%s,email_verification_expires_at=%s
                WHERE id=%s RETURNING id""", (token_hash, expires_at, user["id"]))
            send_account_verification(user["email"], user["nome"], raw_token)
    return {"message":"Se existir uma conta pendente, enviaremos um novo link de confirmação."}


@app.post("/api/auth/esqueci-senha")
def forgot_password(data: ForgotPassword):
    user = one("SELECT id,email,nome,email_verificado FROM usuarios WHERE email=%s", (data.email.lower(),))
    if user and user["email_verificado"]:
        raw_token, token_hash, expires_at = _new_password_reset()
        one("""UPDATE usuarios SET password_reset_token_hash=%s,password_reset_expires_at=%s
            WHERE id=%s RETURNING id""", (token_hash, expires_at, user["id"]))
        send_password_reset(user["email"], user["nome"], raw_token)
    return {"message": "Se esse e-mail estiver cadastrado, enviaremos um link para criar uma nova senha."}


@app.get("/api/auth/redefinir-senha")
def password_reset_page(token: str = Query(min_length=20, max_length=200)):
    return RedirectResponse(url=f"/?reset_password={quote(token)}", status_code=303)


@app.post("/api/auth/redefinir-senha")
def reset_password(data: ResetPassword):
    token_hash = hashlib.sha256(data.token.encode()).hexdigest()
    user = one("""UPDATE usuarios SET senha_hash=%s,password_reset_token_hash=NULL,
        password_reset_expires_at=NULL,email_verificado=TRUE,auth_version=auth_version+1
        WHERE password_reset_token_hash=%s
        AND password_reset_expires_at>NOW() RETURNING id,email""",
        (hash_password(data.senha), token_hash))
    if not user:
        raise HTTPException(400, "Este link de recuperação é inválido ou expirou.")
    return {"message": "Senha atualizada com sucesso. Você já pode entrar."}


@app.get("/api/auth/verificar-email")
def verify_account_email(token: str = Query(min_length=20, max_length=200)):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    login_code = secrets.token_urlsafe(32)
    login_hash = hashlib.sha256(login_code.encode()).hexdigest()
    login_expires_at = datetime.now().astimezone() + timedelta(minutes=10)
    checkout_idempotency_key = secrets.token_hex(24)
    pending = one("""UPDATE cadastros_pendentes SET email_verificado=TRUE,
        email_verification_token_hash=NULL,email_verification_expires_at=NULL,
        checkout_token_hash=%s,checkout_token_expires_at=%s,status='email_verified',
        checkout_idempotency_key=COALESCE(checkout_idempotency_key,%s),atualizado_em=NOW()
        WHERE email_verification_token_hash=%s AND email_verification_expires_at>NOW()
        AND usuario_id IS NULL RETURNING id,email,plano""",
        (login_hash, login_expires_at, checkout_idempotency_key, token_hash))
    if pending:
        return RedirectResponse(
            url=f"/?email_confirmado=sucesso&email={quote(pending['email'])}"
                f"&plan={pending['plano']}&code={quote(login_code)}",
            status_code=303,
        )
    user = one("""UPDATE usuarios SET email_verificado=TRUE,email_verification_token_hash=NULL,
        email_verification_expires_at=NULL,email_login_token_hash=%s,email_login_expires_at=%s
        WHERE email_verification_token_hash=%s
        AND email_verification_expires_at>NOW() AND NOT email_verificado RETURNING id,email""",
        (login_hash, login_expires_at, token_hash))
    status = "sucesso" if user else "invalido"
    email = f"&email={quote(user['email'])}" if user else ""
    shop = one("SELECT subscription_plan FROM barbearias WHERE usuario_id=%s", (user["id"],)) if user else None
    selected_plan = shop["subscription_plan"] if shop and shop["subscription_plan"] in STRIPE_PLANS else ""
    plan = f"&plan={selected_plan}" if selected_plan else ""
    code = f"&code={quote(login_code)}" if user else ""
    return RedirectResponse(url=f"/?email_confirmado={status}{email}{plan}{code}", status_code=303)

@app.post("/api/auth/confirmar-sessao")
def confirm_verification_session(data: VerificationSession, request: Request):
    code_hash = hashlib.sha256(data.code.encode()).hexdigest()
    pending = one("""SELECT * FROM cadastros_pendentes
        WHERE checkout_token_hash=%s AND checkout_token_expires_at>NOW()
        AND email_verificado AND usuario_id IS NULL""", (code_hash,))
    if pending:
        session = _create_pending_checkout(pending, request)
        one("""UPDATE cadastros_pendentes SET checkout_token_hash=NULL,
            checkout_token_expires_at=NULL,atualizado_em=NOW()
            WHERE id=%s AND checkout_token_hash=%s RETURNING id""",
            (pending["id"], code_hash))
        return {"checkout_url": session.url, "subscription_plan": pending["plano"]}
    user = one("""UPDATE usuarios SET email_login_token_hash=NULL,email_login_expires_at=NULL
        WHERE email_login_token_hash=%s AND email_login_expires_at>NOW()
        RETURNING id,nome,auth_version,
        EXISTS(SELECT 1 FROM cf_guard.factors WHERE user_id=usuarios.id) AS has_factor""", (code_hash,))
    if not user:
        raise HTTPException(401, "Este acesso de confirmação expirou ou já foi utilizado.")
    shop = one("""SELECT plano_ativo,subscription_plan,subscription_status
        FROM barbearias WHERE usuario_id=%s""", (user["id"],))
    return access_guard.issue(user, subscription_required=not bool(shop["plano_ativo"]),
        subscription_plan=shop["subscription_plan"], subscription_status=shop["subscription_status"])

@app.post("/api/auth/concluir-pagamento")
def finish_paid_signup(data: CheckoutSessionRequest):
    created = one("""UPDATE cadastros_pendentes pending
        SET checkout_login_consumed_at=NOW(),atualizado_em=NOW()
        FROM usuarios u,barbearias b
        WHERE u.id=pending.usuario_id AND b.usuario_id=u.id
          AND pending.stripe_checkout_session_id=%s
          AND pending.status='paid' AND b.plano_ativo
          AND b.subscription_status IN ('active','trialing')
          AND pending.checkout_login_consumed_at IS NULL
          AND pending.concluido_em>NOW()-INTERVAL '30 minutes'
        RETURNING u.id,u.nome,u.auth_version,
        EXISTS(SELECT 1 FROM cf_guard.factors WHERE user_id=u.id) AS has_factor""", (data.session_id,))
    if not created:
        raise HTTPException(409, "A assinatura ainda está sendo processada.")
    return access_guard.issue(created)

@app.get("/api/barbearia/perfil")
def profile(user=Depends(current_user)): return one("SELECT * FROM barbearias WHERE id=%s",(user["barbearia_id"],))

@app.put("/api/barbearia/aparencia")
def save_booking_appearance(data: BookingAppearance, user=Depends(current_user)):
    return one("""UPDATE barbearias SET booking_theme=%s, booking_mode=%s
        WHERE id=%s RETURNING booking_theme, booking_mode""",
        (data.booking_theme, data.booking_mode, user["barbearia_id"]))


@app.post("/api/barbearia/atualizar")
def update_shop(data: ShopUpdate,user=Depends(current_user)):
    return one("""UPDATE barbearias SET nome=%s,telefone=%s,endereco=%s,cnpj=%s,logo_url=%s,
        email_notificacoes=%s,notificar_novos_agendamentos=%s,public_booking_enabled=%s WHERE id=%s RETURNING *""",
        (data.nome,data.telefone,data.endereco,data.cnpj,data.logo_url,data.email_notificacoes,
         data.notificar_novos_agendamentos,data.public_booking_enabled,user["barbearia_id"]))

@app.get("/api/barbearia/horarios-funcionamento")
def business_hours(user=Depends(current_user)):
    rows = all_rows("""SELECT dia_semana,hora_inicio,hora_fim FROM horarios_funcionamento
        WHERE barbearia_id=%s ORDER BY dia_semana""", (user["barbearia_id"],))
    configured = {row["dia_semana"]: row for row in rows}
    return [{"dia_semana": day, "ativo": day in configured,
        "hora_inicio": configured[day]["hora_inicio"] if day in configured else None,
        "hora_fim": configured[day]["hora_fim"] if day in configured else None} for day in range(7)]

@app.put("/api/barbearia/horarios-funcionamento")
def update_business_hours(items: list[BusinessHour], user=Depends(current_user)):
    if len(items) != 7 or {item.dia_semana for item in items} != set(range(7)):
        raise HTTPException(422, "Informe os sete dias da semana uma única vez")
    active = []
    for item in items:
        if not item.ativo:
            continue
        if item.hora_inicio is None or item.hora_fim is None:
            raise HTTPException(422, "Informe abertura e fechamento nos dias de atendimento")
        if item.hora_inicio >= item.hora_fim:
            raise HTTPException(422, "O horário de fechamento deve ser posterior à abertura")
        active.append(item)
    if not active:
        raise HTTPException(422, "Mantenha pelo menos um dia de atendimento ativo")
    with db() as cur:
        cur.execute("DELETE FROM horarios_funcionamento WHERE barbearia_id=%s", (user["barbearia_id"],))
        cur.executemany("""INSERT INTO horarios_funcionamento(barbearia_id,dia_semana,hora_inicio,hora_fim)
            VALUES(%s,%s,%s,%s)""", [(user["barbearia_id"], item.dia_semana,
                item.hora_inicio, item.hora_fim) for item in active])
    return {"message":"Horários de atendimento atualizados","horarios":business_hours(user)}

@app.get("/api/barbearia/barbeiros")
def barbers(user=Depends(current_user)): return all_rows("SELECT * FROM barbeiros WHERE barbearia_id=%s ORDER BY ativo DESC,nome",(user["barbearia_id"],))


def lunch_window(schedule, day):
    pause = (schedule or {}).get(str(day.weekday()))
    if not pause:
        return None
    return (datetime.combine(day, time.fromisoformat(pause["inicio"])),
            datetime.combine(day, time.fromisoformat(pause["fim"])))


def overlaps_lunch(start, duration, window):
    return bool(window and start < window[1] and start + timedelta(minutes=duration) > window[0])


def check_lunch(schedule, start, duration):
    if start.tzinfo is not None:
        raise HTTPException(422, "Informe a hora local da barbearia.")
    window = lunch_window(schedule, start.date())
    if overlaps_lunch(start, duration, window):
        raise HTTPException(409, f"O atendimento coincide com o almoço das {window[0]:%H:%M} às {window[1]:%H:%M}. Escolha outro horário.")


@app.put("/api/barbearia/pausas-almoco")
def save_lunch(data: LunchSchedule, user=Depends(current_user)):
    shop_id = user["barbearia_id"]
    ids = sorted(data.barbeiro_ids)
    days = sorted(data.dias)
    remove = data.inicio is None and data.fim is None
    if not remove and (not data.inicio or not data.fim or data.inicio >= data.fim):
        raise HTTPException(422, "Informe o início e um retorno posterior ao início do almoço.")
    with db() as cur:
        if not remove:
            cur.execute("""SELECT dia_semana FROM horarios_funcionamento
                WHERE barbearia_id=%s AND dia_semana=ANY(%s)
                AND hora_inicio<=%s AND hora_fim>=%s FOR SHARE""",
                (shop_id, days, data.inicio, data.fim))
            if len(cur.fetchall()) != len(days):
                raise HTTPException(422, "O almoço precisa ficar dentro do expediente de todos os dias selecionados.")
        cur.execute("""SELECT id FROM barbeiros WHERE barbearia_id=%s AND ativo
            AND id=ANY(%s) ORDER BY id FOR UPDATE""", (shop_id, ids))
        if len(cur.fetchall()) != len(ids):
            raise HTTPException(404, "Profissional não encontrado na equipe ativa.")
        # Only merge the selected weekdays, keeping all other lunch times intact.
        changes = {str(day): None if remove else {
            "inicio": data.inicio.strftime("%H:%M"), "fim": data.fim.strftime("%H:%M")
        } for day in days}
        cur.execute("""UPDATE barbeiros SET pausas_almoco=jsonb_strip_nulls(pausas_almoco || %s::jsonb)
            WHERE barbearia_id=%s AND id=ANY(%s) RETURNING id,pausas_almoco""",
            (json.dumps(changes), shop_id, ids))
        updated = cur.fetchall()
        conflicts = 0
        if not remove:
            cur.execute("""SELECT count(*) AS total FROM agendamentos
                WHERE barbearia_id=%s AND barbeiro_id=ANY(%s) AND data_hora>=%s
                AND status IN ('agendado','confirmado','em_andamento')
                AND (extract(isodow FROM data_hora)::int - 1)=ANY(%s)
                AND data_hora < data_hora::date + %s
                AND data_hora + duracao_minutos * interval '1 minute' > data_hora::date + %s""",
                (shop_id, ids, local_now(), days, data.fim, data.inicio))
            conflicts = cur.fetchone()["total"]
    return {"profissionais": updated, "reservas_existentes": conflicts}

def _link_barber_access(cur, barber: dict) -> tuple[str, str, str, str]:
    email = str(barber.get("notification_email") or "").strip().lower()
    if not email:
        raise HTTPException(422, "Cadastre o e-mail do profissional antes de enviar o convite")
    cur.execute("SELECT id FROM usuarios WHERE email=%s FOR UPDATE", (email,))
    invited_user = cur.fetchone()
    if invited_user:
        invited_user_id = invited_user["id"]
        cur.execute("SELECT id FROM barbearias WHERE usuario_id=%s", (invited_user_id,))
        if cur.fetchone():
            raise HTTPException(409, "Este e-mail já pertence ao administrador de outra conta")
        cur.execute("SELECT id FROM barbeiros WHERE usuario_id=%s AND id<>%s",
            (invited_user_id,barber["id"]))
        if cur.fetchone():
            raise HTTPException(409, "Este e-mail já está vinculado a outro profissional")
    else:
        cur.execute("""INSERT INTO usuarios(email,senha_hash,nome,telefone,email_verificado)
            VALUES(%s,%s,%s,%s,FALSE) RETURNING id""", (
                email,hash_password(secrets.token_urlsafe(32)),barber["nome"],
                barber.get("telefone") or "",
            ))
        invited_user_id = cur.fetchone()["id"]
    raw_token, token_hash, expires_at = _new_password_reset()
    cur.execute("""UPDATE usuarios SET password_reset_token_hash=%s,
        password_reset_expires_at=%s WHERE id=%s""",
        (token_hash,expires_at,invited_user_id))
    cur.execute("UPDATE barbeiros SET usuario_id=%s WHERE id=%s",
        (invited_user_id,barber["id"]))
    cur.execute("SELECT nome FROM barbearias WHERE id=%s", (barber["barbearia_id"],))
    shop = cur.fetchone()
    return raw_token,email,barber["nome"],shop["nome"]

def resolve_public_shop(slug:str):
    shop=one("""SELECT id,nome,slug,telefone,endereco,logo_url,plano_ativo,public_booking_enabled,
        booking_theme,booking_mode FROM barbearias WHERE slug=%s""",(slug.lower(),))
    if not shop: raise HTTPException(404,"Barbearia não encontrada. Verifique se o link está correto.")
    if not shop["plano_ativo"] or not shop["public_booking_enabled"]:
        raise HTTPException(403,"Esta barbearia não está recebendo agendamentos no momento.")
    return shop

@app.get("/api/cliente/barbearias")
def public_shops():
    raise HTTPException(410,"A listagem pública de barbearias não está disponível. Use o link exclusivo do estabelecimento.")

@app.get("/api/public/barbearias/{slug}/profissionais")
def public_barbers(slug:str):
    shop=resolve_public_shop(slug)
    return all_rows("SELECT id,nome,foto_url FROM barbeiros WHERE barbearia_id=%s AND ativo ORDER BY nome",(shop["id"],))

@app.get("/api/public/barbearias/{slug}")
def public_shop(slug:str):
    shop=resolve_public_shop(slug)
    logo=shop["logo_url"] or ""
    if not (logo.startswith("https://") or logo.startswith("/assets/")):
        logo=""
    return {"nome":shop["nome"],"slug":shop["slug"],"telefone":shop["telefone"],
        "endereco":shop["endereco"],"logo_url":logo,
        "booking_theme":shop.get("booking_theme", "fluxo"),
        "booking_mode":shop.get("booking_mode", "light")}

@app.get("/api/public/barbearias/{slug}/servicos")
def public_services(slug:str):
    shop=resolve_public_shop(slug)
    return all_rows("SELECT id,nome,descricao,duracao_minutos,preco,imagem_url FROM servicos WHERE barbearia_id=%s AND ativo ORDER BY nome",(shop["id"],))

@app.post("/api/barbearia/barbeiros",status_code=201)
def create_barber(data: Barber,background_tasks:BackgroundTasks,user=Depends(current_user)):
    limit = {"essencial": 1, "profissional": 2}.get(user.get("subscription_plan"))
    if limit is not None:
        total = one("SELECT COUNT(*) total FROM barbeiros WHERE barbearia_id=%s AND ativo",
            (user["barbearia_id"],))["total"]
        if total >= limit:
            raise HTTPException(403, f"Seu plano permite até {limit} profissional(is). Altere o plano para ampliar a equipe.")
    invitation = None
    with db() as cur:
        cur.execute("""INSERT INTO barbeiros(
            barbearia_id,nome,cargo,notification_email,telefone,whatsapp,
            comissao_percentual,foto_url,ativo)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""", (
                user["barbearia_id"],data.nome,data.cargo,data.notification_email,
                data.telefone,data.whatsapp or data.telefone,
                data.comissao_percentual,data.foto_url,data.ativo,
            ))
        row=cur.fetchone()
        if data.enviar_convite:
            invitation=_link_barber_access(cur,row)
    if invitation:
        raw_token,email,name,shop_name=invitation
        background_tasks.add_task(
            send_barber_invitation,email,name,raw_token,shop_name,row["id"])
        row["usuario_id_configurado"]=True
    return row

@app.put("/api/barbearia/barbeiros/{barber_id}")
def update_barber(barber_id:int,data:Barber,background_tasks:BackgroundTasks,user=Depends(current_user)):
    invitation=None
    with db() as cur:
        cur.execute("""UPDATE barbeiros SET nome=%s,cargo=%s,notification_email=%s,
          telefone=%s,whatsapp=%s,comissao_percentual=%s,foto_url=%s,ativo=%s
          WHERE id=%s AND barbearia_id=%s RETURNING *""", (
            data.nome,data.cargo,data.notification_email,data.telefone,
            data.whatsapp or data.telefone,data.comissao_percentual,data.foto_url,
            data.ativo,barber_id,user["barbearia_id"],
        ))
        row=cur.fetchone()
        if row and data.enviar_convite:
            invitation=_link_barber_access(cur,row)
    if not row: raise HTTPException(404,"Barbeiro não encontrado")
    if invitation:
        raw_token,email,name,shop_name=invitation
        background_tasks.add_task(
            send_barber_invitation,email,name,raw_token,shop_name,row["id"])
        row["usuario_id_configurado"]=True
    return row

@app.delete("/api/barbearia/barbeiros/{barber_id}")
def delete_barber(barber_id:int,user=Depends(current_user)):
    row=one("UPDATE barbeiros SET ativo=false WHERE id=%s AND barbearia_id=%s RETURNING id",(barber_id,user["barbearia_id"]))
    if not row: raise HTTPException(404,"Barbeiro não encontrado")
    return {"ok":True}

@app.get("/api/barbeiro/me")
def barber_self_profile(user=Depends(panel_user)):
    if user.get("perfil") != "barbeiro" or not user.get("barbeiro_id"):
        raise HTTPException(403, "Perfil profissional não vinculado")
    row=one("""SELECT id,nome,cargo,notification_email,telefone,whatsapp,
        foto_url,ativo,pausas_almoco FROM barbeiros WHERE id=%s AND barbearia_id=%s""",
        (user["barbeiro_id"],user["barbearia_id"]))
    if not row:raise HTTPException(404,"Profissional não encontrado")
    return row


@app.put("/api/barbeiro/me")
def update_barber_self(data:BarberSelfUpdate,user=Depends(panel_user)):
    if user.get("perfil") != "barbeiro" or not user.get("barbeiro_id"):
        raise HTTPException(403, "Perfil profissional não vinculado")
    row=one("""UPDATE barbeiros SET nome=%s,cargo=%s,notification_email=%s,
        telefone=%s,whatsapp=%s,foto_url=%s
        WHERE id=%s AND barbearia_id=%s AND usuario_id=%s RETURNING
        id,nome,cargo,notification_email,telefone,whatsapp,foto_url,ativo""", (
            data.nome,data.cargo,data.notification_email,data.telefone,
            data.whatsapp or data.telefone,data.foto_url,user["barbeiro_id"],
            user["barbearia_id"],user["id"],
        ))
    if not row:raise HTTPException(404,"Profissional não encontrado")
    return row


@app.get("/api/barbeiro/resumo")
def barber_daily_summary(data:date,user=Depends(panel_user)):
    if user.get("perfil") != "barbeiro" or not user.get("barbeiro_id"):
        raise HTTPException(403,"Resumo individual disponível somente para o colaborador")
    inicio = datetime.combine(data, datetime.min.time())
    fim = inicio + timedelta(days=1)
    summary=one("""SELECT b.nome,b.comissao_percentual,
        COUNT(a.id) FILTER (WHERE a.status IN ('concluido','realizado')) cortes,
        COALESCE(SUM(a.preco) FILTER (WHERE a.status IN ('concluido','realizado')),0) faturamento,
        COALESCE(SUM(a.preco*b.comissao_percentual/100)
            FILTER (WHERE a.status IN ('concluido','realizado')),0) comissao
        FROM barbeiros b LEFT JOIN agendamentos a ON a.barbeiro_id=b.id
            AND a.barbearia_id=b.barbearia_id AND a.data_hora>=%s AND a.data_hora<%s
        WHERE b.id=%s AND b.barbearia_id=%s AND b.usuario_id=%s
        GROUP BY b.id""",(inicio,fim,user["barbeiro_id"],user["barbearia_id"],user["id"]))
    if not summary:raise HTTPException(404,"Profissional não encontrado")
    return summary


@app.get("/api/barbeiro/insights")
def barber_insights(
    periodo:str=Query("mensal",pattern="^(mensal|anual)$"),
    mes:int=Query(1,ge=1,le=12),
    ano:int=Query(...,ge=2020,le=2100),
    user=Depends(panel_user),
):
    require_plan(user, "profissional", "relatorios")
    if periodo == "anual":
        require_plan(user, "premium", "anual")
    if user.get("perfil") != "barbeiro" or not user.get("barbeiro_id"):
        raise HTTPException(403,"Insights individuais disponíveis somente para o colaborador")
    inicio=date(ano,mes,1) if periodo=="mensal" else date(ano,1,1)
    fim=(date(ano+1,1,1) if mes==12 else date(ano,mes+1,1)) if periodo=="mensal" else date(ano+1,1,1)
    bucket="day" if periodo=="mensal" else "month"
    params=(user["barbeiro_id"],user["barbearia_id"],user["id"],inicio,fim)
    pontos=all_rows(f"""SELECT date_trunc('{bucket}',a.data_hora)::date periodo,
        COUNT(*) atendimentos,COALESCE(SUM(a.preco),0) faturamento,
        COALESCE(SUM(a.preco*b.comissao_percentual/100),0) comissao
        FROM barbeiros b JOIN agendamentos a ON a.barbeiro_id=b.id
        WHERE b.id=%s AND b.barbearia_id=%s AND b.usuario_id=%s
        AND a.data_hora>=%s AND a.data_hora<%s
        AND a.status IN ('concluido','realizado') GROUP BY 1 ORDER BY 1""",params)
    total=one("""SELECT COUNT(a.id) atendimentos,COALESCE(SUM(a.preco),0) faturamento,
        COALESCE(AVG(a.preco),0) ticket_medio,
        COALESCE(SUM(a.preco*b.comissao_percentual/100),0) comissao
        FROM barbeiros b LEFT JOIN agendamentos a ON a.barbeiro_id=b.id
        AND a.data_hora>=%s AND a.data_hora<%s
        AND a.status IN ('concluido','realizado')
        WHERE b.id=%s AND b.barbearia_id=%s AND b.usuario_id=%s""",
        (inicio,fim,user["barbeiro_id"],user["barbearia_id"],user["id"]))
    if not total:raise HTTPException(404,"Profissional não encontrado")
    melhor=max(pontos,key=lambda item:item["atendimentos"],default=None)
    return {"periodo":periodo,"inicio":inicio,"fim":fim,"total":total,
        "pontos":pontos,"melhor_periodo":melhor}


@app.get("/api/servicos")
def services(user=Depends(panel_user)):
    return all_rows("SELECT * FROM servicos WHERE barbearia_id=%s AND ativo ORDER BY nome",(user["barbearia_id"],))

@app.post("/api/servicos",status_code=201)
def create_service(data:Service,user=Depends(current_user)):
    return one("INSERT INTO servicos(barbearia_id,nome,descricao,duracao_minutos,preco,imagem_url) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",(user["barbearia_id"],data.nome,data.descricao,data.duracao_minutos,data.preco,data.imagem_url))

@app.put("/api/servicos/{service_id}")
def update_service(service_id:int,data:Service,user=Depends(current_user)):
    row=one("UPDATE servicos SET nome=%s,descricao=%s,duracao_minutos=%s,preco=%s,imagem_url=%s WHERE id=%s AND barbearia_id=%s AND ativo RETURNING *",(data.nome,data.descricao,data.duracao_minutos,data.preco,data.imagem_url,service_id,user["barbearia_id"]))
    if not row: raise HTTPException(404,"Serviço não encontrado")
    return row

@app.delete("/api/servicos/{service_id}")
def delete_service(service_id:int,user=Depends(current_user)):
    row=one("UPDATE servicos SET ativo=false WHERE id=%s AND barbearia_id=%s RETURNING id",(service_id,user["barbearia_id"]))
    if not row: raise HTTPException(404,"Serviço não encontrado")
    return {"ok":True}

def insert_appointment(data, shop_id):
    try:
        with db() as cur:
            return _insert_appointment(cur, data, shop_id)
    except IntegrityError as error:
        raise HTTPException(409,"Este horário acabou de ser ocupado") from error


def _insert_appointment(cur, data, shop_id):
    cur.execute("""SELECT id,nome,duracao_minutos,preco,
      (SELECT pausas_almoco FROM barbeiros WHERE id=%s AND barbearia_id=%s AND ativo FOR SHARE)
      AS pausas_almoco FROM servicos
      WHERE barbearia_id=%s AND ativo AND (id=%s OR (%s::int IS NULL AND nome=%s))
      ORDER BY CASE WHEN id=%s THEN 0 ELSE 1 END LIMIT 1""",
      (data.barbeiro_id,shop_id,shop_id,data.servico_id,data.servico_id,data.servico,data.servico_id))
    service=cur.fetchone()
    if not service:
        raise HTTPException(404,"Serviço não encontrado")
    if not isinstance(data, CompletedAppointment):
        check_lunch(service.get("pausas_almoco"), data.data_hora, service["duracao_minutos"])
    cur.execute("""INSERT INTO agendamentos(
      barbearia_id,barbeiro_id,servico_id,cliente_nome,cliente_telefone,cliente_email,
      data_hora,duracao_minutos,servico,preco,observacoes,whatsapp_autorizado)
      SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
      WHERE EXISTS(SELECT 1 FROM barbeiros WHERE id=%s AND barbearia_id=%s AND ativo)
      RETURNING *""",
      (shop_id,data.barbeiro_id,service["id"],data.cliente_nome,data.cliente_telefone,
       data.cliente_email,data.data_hora,service["duracao_minutos"],service["nome"],
       service["preco"],data.observacoes,data.whatsapp_autorizado,
       data.barbeiro_id,shop_id))
    row=cur.fetchone()
    if row and data.cliente_telefone:
        cur.execute("""INSERT INTO clientes(
      barbearia_id,nome,telefone,email,whatsapp_autorizado,atualizado_em)
      VALUES(%s,%s,%s,%s,%s,NOW())
      ON CONFLICT(barbearia_id,telefone) DO UPDATE SET
        nome=EXCLUDED.nome,
        email=COALESCE(EXCLUDED.email,clientes.email),
        whatsapp_autorizado=clientes.whatsapp_autorizado OR EXCLUDED.whatsapp_autorizado,
        atualizado_em=NOW()
      RETURNING id""",
      (shop_id,data.cliente_nome,data.cliente_telefone,data.cliente_email,
       data.whatsapp_autorizado))
    return row


@app.get("/api/agendamentos")
def appointments(data:date|None=None,barbeiro_id:int|None=None,user=Depends(panel_user)):
    clauses=["a.barbearia_id=%s"]
    params=[user["barbearia_id"]]
    if data is not None:
        clauses.extend(["a.data_hora>=%s","a.data_hora<%s"])
        params.extend([datetime.combine(data,datetime.min.time()),
                       datetime.combine(data+timedelta(days=1),datetime.min.time())])
    if user.get("perfil") == "barbeiro":
        clauses.append("a.barbeiro_id=%s")
        params.append(user["barbeiro_id"])
    elif barbeiro_id is not None:
        clauses.append("a.barbeiro_id=%s")
        params.append(barbeiro_id)
    return all_rows(f"""SELECT a.*,b.nome barbeiro_nome FROM agendamentos a
      JOIN barbeiros b ON b.id=a.barbeiro_id
      WHERE {' AND '.join(clauses)} ORDER BY a.data_hora""",tuple(params))

@app.get("/api/agendamentos/semana")
def weekly_appointments(
    inicio: date,
    fim: date,
    user=Depends(panel_user),
):
    if fim < inicio or (fim - inicio).days > 7:
        raise HTTPException(422, "Período da agenda inválido")
    barber_clause = " AND a.barbeiro_id=%s" if user.get("perfil") == "barbeiro" else ""
    inicio_data = datetime.combine(inicio, datetime.min.time())
    fim_exclusivo = datetime.combine(fim + timedelta(days=1), datetime.min.time())
    params = [user["barbearia_id"],inicio_data,fim_exclusivo]
    if barber_clause:
        params.append(user["barbeiro_id"])
    return all_rows(f"""SELECT a.*,b.nome barbeiro_nome
      FROM agendamentos a JOIN barbeiros b ON b.id=a.barbeiro_id
      WHERE a.barbearia_id=%s AND a.data_hora>=%s AND a.data_hora<%s
      {barber_clause} ORDER BY a.data_hora""",tuple(params))

@app.post("/api/agendamentos",status_code=201)
def create_appointment(data: Appointment,background_tasks:BackgroundTasks,user=Depends(panel_user)):
    if user.get("perfil") == "barbeiro":
        data = data.model_copy(update={"barbeiro_id": user["barbeiro_id"]})
    row=insert_appointment(data,user["barbearia_id"])
    if not row: raise HTTPException(404,"Barbeiro não encontrado")
    dispatch_whatsapp(background_tasks)
    if data.cliente_email:
        background_tasks.add_task(send_appointment_confirmation,row["id"])
    background_tasks.add_task(send_owner_notification,row["id"])
    background_tasks.add_task(send_appointment_push,row["id"],"novo")
    return row


PRICE_SCHEMA_ERROR = "Atualize o banco com a migração 023 antes de ajustar o valor do atendimento."


@app.post("/api/agendamentos/realizados", status_code=201)
def record_completed_appointment(data: CompletedAppointment, user=Depends(panel_user)):
    now = local_now()
    if data.data_hora > now:
        raise HTTPException(422, "Informe a data e a hora em que o corte já aconteceu.")
    if user.get("perfil") == "barbeiro":
        data = data.model_copy(update={"barbeiro_id": user["barbeiro_id"]})
    try:
        with db() as cur:
            row = _insert_appointment(cur, data, user["barbearia_id"])
            if not row:
                raise HTTPException(404, "Profissional não encontrado")
            visit_at = data.data_hora.replace(tzinfo=app_timezone())
            return complete_saved_appointment(cur, row, data.forma_pagamento, actor=user,
                                              final_price=data.valor_final, visit_at=visit_at,
                                              received_today=data.recebido_hoje or data.data_hora.date() == now.date())
    except PaymentSchemaRequiredError:
        raise HTTPException(503, PRICE_SCHEMA_ERROR)
    except errors.UniqueViolation as error:
        if error.diag.constraint_name != "agenda_slot_ativo":
            raise
        raise HTTPException(409, "Já existe um atendimento nesse horário para este profissional. Se for o mesmo corte, conclua pela Agenda.") from error


@app.put("/api/agendamentos/{appointment_id}")
def update_appointment(appointment_id:int,data:AppointmentUpdate,
    background_tasks:BackgroundTasks,user=Depends(panel_user)):
    barber_mode = user.get("perfil") == "barbeiro"
    access_clause = " AND barbeiro_id=%s" if barber_mode else ""
    access_params = ((appointment_id,user["barbearia_id"],user["barbeiro_id"])
        if barber_mode else (appointment_id,user["barbearia_id"]))
    before=one(f"SELECT * FROM agendamentos WHERE id=%s AND barbearia_id=%s{access_clause}",
        access_params)
    if not before:raise HTTPException(404,"Agendamento não encontrado")
    if barber_mode and (
        (data.barbeiro_id is not None and data.barbeiro_id != user["barbeiro_id"])
        or data.servico is not None or data.preco is not None
    ):
        raise HTTPException(403,"O colaborador pode alterar somente os próprios agendamentos")
    if data.status in ('concluido','realizado'):
        if data.forma_pagamento is None:
            raise HTTPException(422,"Informe a forma de pagamento ou marque como pendente.")
        return _complete_panel_appointment(appointment_id, data.forma_pagamento, user, data.valor_final)
    if data.forma_pagamento is not None or data.valor_final is not None:
        raise HTTPException(422,"Registre o valor e a forma de pagamento ao concluir o atendimento.")
    values=data.model_dump(exclude_none=True)
    # O preço e o nome do serviço sempre vêm do cadastro da própria barbearia.
    values.pop("preco",None)
    values.pop("servico",None)
    if barber_mode:
        values.pop("barbeiro_id",None)
    if data.barbeiro_id is not None:
        valid_barber=one("""SELECT id FROM barbeiros WHERE id=%s
            AND barbearia_id=%s AND ativo""",
            (data.barbeiro_id,user["barbearia_id"]))
        if not valid_barber:raise HTTPException(404,"Profissional não encontrado")
    if data.servico_id is not None:
        if before["status"] in ("concluido", "realizado"):
            raise HTTPException(409, "Atendimento concluído. Para ajustar o valor, corrija o pagamento.")
        # Uma conclusão concorrente também não pode ter o valor sobrescrito pelo catálogo.
        access_clause += " AND status NOT IN ('concluido','realizado')"
        service=one("""SELECT id,nome,duracao_minutos,preco FROM servicos
            WHERE id=%s AND barbearia_id=%s AND ativo""",
            (data.servico_id,user["barbearia_id"]))
        if not service:raise HTTPException(404,"Serviço não encontrado")
        values.update({
            "servico_id": service["id"],
            "servico": service["nome"],
            "duracao_minutos": service["duracao_minutos"],
            "preco": service["preco"],
        })
    if data.status and data.status not in ('agendado','confirmado','em_andamento','cancelado','nao_compareceu'): raise HTTPException(422,"Status inválido")
    if not values:
        current=one("SELECT * FROM agendamentos WHERE id=%s AND barbearia_id=%s",
            (appointment_id,user["barbearia_id"]))
    else:
        assignments=",".join(f"{key}=%s" for key in values)
        with db() as cur:
            # Check only changes to the occupied interval. Existing bookings can still
            # be confirmed, cancelled or completed after a new pause has been saved.
            changed = any(key in values and values[key] != before.get(key)
                          for key in ("data_hora", "barbeiro_id", "duracao_minutos"))
            reopened = before["status"] in ("cancelado", "nao_compareceu")
            if (changed or reopened) and values.get("status", before["status"]) in ("agendado", "confirmado", "em_andamento"):
                cur.execute("""SELECT pausas_almoco FROM barbeiros
                    WHERE id=%s AND barbearia_id=%s FOR SHARE""",
                    (values.get("barbeiro_id", before["barbeiro_id"]), user["barbearia_id"]))
                target = cur.fetchone()
                if not target:
                    raise HTTPException(404, "Profissional não encontrado")
                check_lunch(target["pausas_almoco"], values.get("data_hora", before["data_hora"]),
                            values.get("duracao_minutos", before["duracao_minutos"]))
            cur.execute(f"""UPDATE agendamentos SET {assignments},atualizado_em=NOW()
              WHERE id=%s AND barbearia_id=%s{access_clause} RETURNING *""",
              (*values.values(),*access_params))
            current = cur.fetchone()
    if not current: raise HTTPException(404,"Agendamento não encontrado")
    if values.get("status") == "cancelado" and before["status"] != "cancelado":
        background_tasks.add_task(
            send_barber_appointment_notification,appointment_id,"cancelado",
            f"cancelado-{current['atualizado_em'].isoformat()}")
        background_tasks.add_task(send_appointment_push,appointment_id,"cancelado")
    elif values.get("status") == "confirmado" and before["status"] != "confirmado":
        background_tasks.add_task(send_appointment_push,appointment_id,"confirmado")
    elif values.get("status") == "nao_compareceu" and before["status"] != "nao_compareceu":
        background_tasks.add_task(send_appointment_push,appointment_id,"nao_compareceu")
    elif (
        ("data_hora" in values and values["data_hora"] != before["data_hora"])
        or ("barbeiro_id" in values and values["barbeiro_id"] != before["barbeiro_id"])
    ):
        background_tasks.add_task(
            send_barber_appointment_notification,appointment_id,"reagendado",
            f"reagendado-{current['atualizado_em'].isoformat()}")
        background_tasks.add_task(send_appointment_push,appointment_id,"reagendado")
    return current

def _complete_panel_appointment(appointment_id: int, payment_method: str, user: dict,
                                final_price: Decimal | None = None):
    try:
        return complete_appointment(appointment_id, user["barbearia_id"], payment_method,
                                    actor=user, barber_id=user.get("barbeiro_id"), final_price=final_price)
    except PaymentSchemaRequiredError:
        raise HTTPException(503, PRICE_SCHEMA_ERROR)
    except AppointmentNotFoundError:
        raise HTTPException(404,"Agendamento não encontrado")
    except InvalidAppointmentStatusError:
        raise HTTPException(409,"Agendamento cancelado não pode ser concluído")


@app.patch("/api/agendamentos/{appointment_id}/concluir")
def conclude_appointment(appointment_id:int,data:AppointmentCompletion,user=Depends(panel_user)):
    return {
        "message":"Agendamento concluído e dados de contato removidos com sucesso.",
        "agendamento":_complete_panel_appointment(appointment_id, data.forma_pagamento, user, data.valor_final),
    }


@app.patch("/api/agendamentos/{appointment_id}/pagamento")
def register_appointment_payment(appointment_id: int, data: AppointmentPaymentUpdate, user=Depends(panel_user)):
    try:
        appointment = update_appointment_payment(appointment_id, user["barbearia_id"], data.forma_pagamento,
                                                 actor=user, barber_id=user.get("barbeiro_id"), reason=data.motivo,
                                                 final_price=data.valor_final)
    except PaymentSchemaRequiredError:
        raise HTTPException(503, PRICE_SCHEMA_ERROR)
    except AppointmentNotFoundError:
        raise HTTPException(404, "Agendamento não encontrado")
    except InvalidAppointmentStatusError:
        raise HTTPException(409, "Conclua o atendimento antes de registrar o pagamento.")
    except PaymentCorrectionReasonError:
        raise HTTPException(422, "Informe o motivo da correção do pagamento.")
    return {"message": "Pagamento atualizado com sucesso.", "agendamento": appointment}


@app.get("/api/agendamentos/{appointment_id}/pagamento/historico")
def appointment_payment_history(appointment_id: int, user=Depends(panel_user)):
    barber_id = user.get("barbeiro_id")
    params = (appointment_id, user["barbearia_id"])
    barber_filter = ""
    if barber_id is not None:
        barber_filter = " AND a.barbeiro_id=%s"
        params += (barber_id,)
    rows = all_rows("""SELECT h.acao,h.forma_anterior,h.forma_nova,h.usuario_nome,h.criado_em,h.motivo,
        (to_jsonb(h)->>'valor_anterior')::numeric AS valor_anterior,
        (to_jsonb(h)->>'valor_novo')::numeric AS valor_novo
        FROM agendamentos a LEFT JOIN agendamento_pagamento_historico h
          ON h.agendamento_id=a.id AND h.barbearia_id=a.barbearia_id
        WHERE a.id=%s AND a.barbearia_id=%s""" + barber_filter + " ORDER BY h.id DESC", params)
    if not rows:
        raise HTTPException(404, "Agendamento não encontrado")
    return {"historico": [row for row in rows if row["acao"] is not None]}

@app.delete("/api/agendamentos/{appointment_id}")
def cancel(appointment_id:int,background_tasks:BackgroundTasks,user=Depends(panel_user)):
    barber_clause = " AND barbeiro_id=%s" if user.get("perfil") == "barbeiro" else ""
    params = [appointment_id,user["barbearia_id"]]
    if barber_clause:
        params.append(user["barbeiro_id"])
    row=one(f"""UPDATE agendamentos SET status='cancelado',atualizado_em=NOW()
        WHERE id=%s AND barbearia_id=%s{barber_clause} AND status<>'cancelado'
        RETURNING id,atualizado_em""",tuple(params))
    if not row: raise HTTPException(404,"Agendamento não encontrado")
    background_tasks.add_task(
        send_barber_appointment_notification,appointment_id,"cancelado",
        f"cancelado-{row['atualizado_em'].isoformat()}")
    background_tasks.add_task(send_appointment_push,appointment_id,"cancelado")
    return {"ok":True}

@app.delete("/api/agendamentos/{appointment_id}/remover")
def remove_cancelled_appointment(appointment_id:int,user=Depends(panel_user)):
    with db() as cur:
        barber_clause = " AND barbeiro_id=%s" if user.get("perfil") == "barbeiro" else ""
        params = [appointment_id,user["barbearia_id"]]
        if barber_clause:
            params.append(user["barbeiro_id"])
        cur.execute(f"""SELECT id FROM agendamentos WHERE id=%s AND barbearia_id=%s{barber_clause}
            AND status IN ('cancelado','nao_compareceu','concluido','realizado')""",tuple(params))
        if not cur.fetchone(): raise HTTPException(409,"Somente agendamentos encerrados podem ser apagados")
        cur.execute("DELETE FROM pagamentos WHERE agendamento_id=%s",(appointment_id,))
        cur.execute("DELETE FROM vendas_produto WHERE agendamento_id=%s",(appointment_id,))
        cur.execute("DELETE FROM agendamentos WHERE id=%s",(appointment_id,))
    return {"ok":True}

def available(shop_id:int, day:date, barber_id:int|None, duration:int=30):
    hours = one("""SELECT h.hora_inicio,h.hora_fim, ARRAY(
        SELECT b.pausas_almoco FROM barbeiros b WHERE b.barbearia_id=h.barbearia_id
        AND b.ativo AND (%s::int IS NULL OR b.id=%s)
        ) AS schedules FROM horarios_funcionamento h
        WHERE h.barbearia_id=%s AND h.dia_semana=%s""",
        (barber_id, barber_id, shop_id, day.weekday()))
    if not hours:return []
    day_start=datetime.combine(day,datetime.min.time())
    day_end=day_start+timedelta(days=1)
    clauses=["barbearia_id=%s","data_hora>=%s","data_hora<%s","status<>'cancelado'"]
    params=[shop_id,day_start,day_end]
    if barber_id is not None:
        clauses.append("barbeiro_id=%s")
        params.append(barber_id)
    busy=all_rows(f"""SELECT data_hora,duracao_minutos FROM agendamentos
      WHERE {' AND '.join(clauses)}""",tuple(params))
    start = datetime.combine(day, hours["hora_inicio"])
    end = datetime.combine(day, hours["hora_fim"])
    windows = [lunch_window(schedule, day) for schedule in hours.get("schedules", [])]
    # Keep the existing half-hour grid and also offer the exact return, e.g. 12:40.
    candidates = {window[1] for window in windows if window and start <= window[1] < end}
    cursor = start
    while cursor < end:
        candidates.add(cursor)
        cursor += timedelta(minutes=30)
    slots = []
    now = local_now()
    for cursor in sorted(candidates):
        candidate_end=cursor+timedelta(minutes=duration)
        if candidate_end > end or (windows and all(overlaps_lunch(cursor, duration, w) for w in windows)):
            continue
        free=all(candidate_end<=item["data_hora"] or cursor>=item["data_hora"]+timedelta(minutes=item["duracao_minutos"]) for item in busy)
        if free and cursor>now: slots.append(cursor.strftime('%H:%M'))
    return slots

@app.get("/api/agendamentos/horarios-disponiveis")
def owner_slots(data:date,barbeiro_id:int|None=None,servico_id:int|None=None,user=Depends(panel_user)):
    if user.get("perfil") == "barbeiro":
        barbeiro_id=user["barbeiro_id"]
    shop_id = user["barbearia_id"]
    if servico_id is None:
        return {"horarios": available(shop_id, data, barbeiro_id)}
    service = one("SELECT duracao_minutos FROM servicos WHERE id=%s AND barbearia_id=%s AND ativo",
                  (servico_id, shop_id))
    if not service:
        raise HTTPException(404, "Serviço não encontrado")
    return {"horarios": available(shop_id, data, barbeiro_id, service["duracao_minutos"])}

def validate_public_selection(shop_id:int,barbeiro_id:int,servico_id:int):
    barber=one("SELECT id FROM barbeiros WHERE id=%s AND barbearia_id=%s AND ativo",(barbeiro_id,shop_id))
    if not barber: raise HTTPException(404,"Profissional não encontrado para esta barbearia")
    service=one("SELECT duracao_minutos FROM servicos WHERE id=%s AND barbearia_id=%s AND ativo",(servico_id,shop_id))
    if not service: raise HTTPException(404,"Serviço não encontrado para esta barbearia")
    return service

@app.get("/api/public/barbearias/{slug}/horarios")
def public_slots(slug:str,data:date,barbeiro_id:int,servico_id:int):
    shop=resolve_public_shop(slug)
    service=validate_public_selection(shop["id"],barbeiro_id,servico_id)
    return {"horarios":available(shop["id"],data,barbeiro_id,service["duracao_minutos"])}
@app.post("/api/public/barbearias/{slug}/agendamentos",status_code=201)
def public_create(slug:str,data:PublicAppointment,background_tasks:BackgroundTasks):
    shop=resolve_public_shop(slug)
    service=validate_public_selection(shop["id"],data.barbeiro_id,data.servico_id)
    slots=available(shop["id"],data.data_hora.date(),data.barbeiro_id,service["duracao_minutos"])
    if data.data_hora.strftime("%H:%M") not in slots:
        raise HTTPException(409,"Este horário não está mais disponível")
    row=insert_appointment(data,shop["id"])
    if not row: raise HTTPException(404,"Barbeiro não encontrado")
    dispatch_whatsapp(background_tasks)
    background_tasks.add_task(send_appointment_confirmation,row["id"])
    background_tasks.add_task(send_owner_notification,row["id"])
    background_tasks.add_task(send_appointment_push,row["id"],"novo")
    return row
@app.get("/api/public/barbearias/{slug}/reservas/{telefone}")
def my_appointment(slug:str,telefone:str):
    raise HTTPException(403,"Para consultar seus agendamentos, entre em contato com a barbearia.")
@app.post("/api/cliente/confirmar")
def confirm(data:ConfirmRequest):
    raise HTTPException(410,"Esta confirmação pública foi desativada")

@app.get("/api/produtos")
def products(user=Depends(current_user)): return all_rows("SELECT * FROM produtos WHERE barbearia_id=%s ORDER BY nome",(user["barbearia_id"],))
@app.post("/api/produtos",status_code=201)
def create_product(data:Product,user=Depends(current_user)): return one("INSERT INTO produtos(barbearia_id,nome,preco,custo_unitario,quantidade_estoque) VALUES(%s,%s,%s,%s,%s) RETURNING *",(user["barbearia_id"],data.nome,data.preco,data.custo_unitario,data.quantidade_estoque))
@app.put("/api/produtos/{product_id}")
def update_product(product_id:int,data:Product,user=Depends(current_user)): return one("UPDATE produtos SET nome=%s,preco=%s,custo_unitario=%s,quantidade_estoque=%s WHERE id=%s AND barbearia_id=%s RETURNING *",(data.nome,data.preco,data.custo_unitario,data.quantidade_estoque,product_id,user["barbearia_id"]))
@app.delete("/api/produtos/{product_id}")
def delete_product(product_id:int,user=Depends(current_user)):
    if not one("DELETE FROM produtos WHERE id=%s AND barbearia_id=%s RETURNING id",(product_id,user["barbearia_id"])): raise HTTPException(404,"Produto não encontrado")
    return {"ok":True}
@app.post("/api/agendamentos/{appointment_id}/adicionar-produto")
def sell_product(appointment_id:int,data:ProductSale,user=Depends(current_user)):
    with db() as cur:
        cur.execute("SELECT id FROM agendamentos WHERE id=%s AND barbearia_id=%s",
            (appointment_id,user["barbearia_id"]))
        if not cur.fetchone():raise HTTPException(404,"Atendimento não encontrado")
        cur.execute("UPDATE produtos SET quantidade_estoque=quantidade_estoque-%s WHERE id=%s AND barbearia_id=%s AND quantidade_estoque>=%s RETURNING preco,custo_unitario",(data.quantidade,data.produto_id,user["barbearia_id"],data.quantidade)); p=cur.fetchone()
        if not p: raise HTTPException(409,"Estoque insuficiente")
        cur.execute("INSERT INTO vendas_produto(agendamento_id,produto_id,quantidade,preco_unitario,custo_unitario) VALUES(%s,%s,%s,%s,%s) RETURNING *",(appointment_id,data.produto_id,data.quantidade,p["preco"],p["custo_unitario"])); return cur.fetchone()
@app.get("/api/agendamentos/{appointment_id}/produtos")
def appointment_products(appointment_id:int,user=Depends(current_user)): return all_rows("SELECT v.*,p.nome FROM vendas_produto v JOIN produtos p ON p.id=v.produto_id JOIN agendamentos a ON a.id=v.agendamento_id WHERE v.agendamento_id=%s AND a.barbearia_id=%s",(appointment_id,user["barbearia_id"]))

EXPENSE_CATEGORIES = {
    "aluguel": "Aluguel", "agua": "Água", "energia": "Energia",
    "internet": "Internet", "materiais": "Materiais", "marketing": "Marketing",
    "manutencao": "Manutenção", "impostos": "Impostos", "outros": "Outros",
}

@app.get("/api/despesas")
def expenses(mes:int=Query(...,ge=1,le=12),ano:int=Query(...,ge=2020,le=2100),user=Depends(current_user)):
    rows=all_rows("""SELECT * FROM despesas WHERE barbearia_id=%s
        AND data>=%s AND data<%s ORDER BY data DESC,id DESC""",
        (user["barbearia_id"],date(ano,mes,1),date(ano+1,1,1) if mes==12 else date(ano,mes+1,1)))
    for item in rows:item["categoria_label"]=EXPENSE_CATEGORIES.get(item["categoria"],item["categoria"].title())
    return rows

@app.post("/api/despesas",status_code=201)
def create_expense(data:Expense,user=Depends(current_user)):
    return one("""INSERT INTO despesas(barbearia_id,descricao,categoria,valor,data,recorrente,observacao)
        VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (user["barbearia_id"],data.descricao,data.categoria,data.valor,data.data,data.recorrente,data.observacao))

@app.put("/api/despesas/{expense_id}")
def update_expense(expense_id:int,data:Expense,user=Depends(current_user)):
    row=one("""UPDATE despesas SET descricao=%s,categoria=%s,valor=%s,data=%s,
        recorrente=%s,observacao=%s,atualizado_em=NOW()
        WHERE id=%s AND barbearia_id=%s RETURNING *""",
        (data.descricao,data.categoria,data.valor,data.data,data.recorrente,data.observacao,expense_id,user["barbearia_id"]))
    if not row:raise HTTPException(404,"Despesa não encontrada")
    return row

@app.delete("/api/despesas/{expense_id}")
def delete_expense(expense_id:int,user=Depends(current_user)):
    if not one("DELETE FROM despesas WHERE id=%s AND barbearia_id=%s RETURNING id",(expense_id,user["barbearia_id"])):
        raise HTTPException(404,"Despesa não encontrada")
    return {"ok":True}

def financial_data(shop_id: int, mes: int, ano: int | None, barbeiro_id: int | None = None,
                   periodo: str = "mensal", data_inicio: date | None = None, data_fim: date | None = None):
    # The dates on screen are inclusive. SQL uses the next midnight as an exclusive bound.
    if periodo == "personalizado":
        if not data_inicio or not data_fim:
            raise HTTPException(422, "Escolha as duas datas do período.")
        if data_inicio > data_fim:
            raise HTTPException(422, "A data final deve ser igual ou posterior à inicial.")
        if data_inicio.year < 2020 or data_fim.year > 2100:
            raise HTTPException(422, "Escolha datas entre 2020 e 2100.")
        inicio, fim = data_inicio, data_fim + timedelta(days=1)
        mes, ano = inicio.month, inicio.year
        label = f"{inicio:%d/%m/%Y} a {data_fim:%d/%m/%Y}"
    else:
        if ano is None:
            raise HTTPException(422, "Informe o ano.")
        inicio = date(ano, 1 if periodo == "anual" else mes, 1)
        fim = date(ano+1, 1, 1) if periodo == "anual" or mes == 12 else date(ano, mes+1, 1)
        label = str(ano) if periodo == "anual" else f"{mes:02d}/{ano}"
    shop=one("SELECT nome FROM barbearias WHERE id=%s",(shop_id,))
    barber_filter=""
    barber_params=()
    professional=None
    if barbeiro_id is not None:
        professional=one("SELECT id,nome FROM barbeiros WHERE id=%s AND barbearia_id=%s",(barbeiro_id,shop_id))
        if not professional:
            raise HTTPException(404,"Profissional não encontrado")
        barber_filter=" AND a.barbeiro_id=%s"
        barber_params=(barbeiro_id,)
    appointments=all_rows("""SELECT a.data_hora,a.cliente_nome,a.servico,a.preco,a.forma_pagamento,
        a.pagamento_pendente,b.nome barbeiro_nome,
        ROUND(a.preco*b.comissao_percentual/100,2) comissao
        FROM agendamentos a JOIN barbeiros b ON b.id=a.barbeiro_id
        WHERE a.barbearia_id=%s AND a.data_hora>=%s AND a.data_hora<%s
        AND a.status IN ('concluido','realizado')""" + barber_filter + " ORDER BY a.data_hora",(shop_id,inicio,fim,*barber_params))
    sales=all_rows("""SELECT v.criado_em,a.data_hora,p.nome produto_nome,v.quantidade,v.preco_unitario,v.custo_unitario,
        v.quantidade*v.preco_unitario total_venda,v.quantidade*v.custo_unitario total_custo
        FROM vendas_produto v JOIN produtos p ON p.id=v.produto_id
        JOIN agendamentos a ON a.id=v.agendamento_id
        WHERE a.barbearia_id=%s AND a.data_hora>=%s AND a.data_hora<%s
        AND a.status IN ('concluido','realizado')""" + barber_filter + " ORDER BY v.criado_em",(shop_id,inicio,fim,*barber_params))
    expense_rows=[] if barbeiro_id is not None else all_rows("""SELECT * FROM despesas WHERE barbearia_id=%s
        AND data>=%s AND data<%s ORDER BY data DESC,id DESC""",(shop_id,inicio,fim))
    for item in expense_rows:item["categoria_label"]=EXPENSE_CATEGORIES.get(item["categoria"],item["categoria"].title())
    zero=Decimal("0")
    service_revenue=sum((Decimal(item["preco"]) for item in appointments),zero)
    payment_totals = dict.fromkeys(("pix", "dinheiro", "cartao", "pendente", "sem_registro"), zero)
    for item in appointments:
        category = "pendente" if item.get("pagamento_pendente") else item.get("forma_pagamento") or "sem_registro"
        payment_totals[category] += Decimal(item["preco"])
    product_revenue=sum((Decimal(item["total_venda"]) for item in sales),zero)
    commissions=sum((Decimal(item["comissao"]) for item in appointments),zero)
    product_costs=sum((Decimal(item["total_custo"]) for item in sales),zero)
    expenses_total=sum((Decimal(item["valor"]) for item in expense_rows),zero)
    gross_revenue=service_revenue+product_revenue
    net_profit=gross_revenue-commissions-product_costs-expenses_total
    return {"barbearia_nome":shop["nome"],"profissional":professional["nome"] if professional else None,"periodo":periodo,"mes":mes,"ano":ano,
        "periodo_label":label,"inicio":inicio,"fim":fim,
        "faturamento_servicos":service_revenue,"faturamento_produtos":product_revenue,
        "recebimentos_servicos":payment_totals,
        "faturamento_total":gross_revenue,"comissoes":commissions,
        "custos_produtos":product_costs,"despesas_total":expenses_total,
        "lucro_liquido":net_profit,
        "margem_liquida":(net_profit/gross_revenue*100 if gross_revenue else 0),
        "atendimentos":len(appointments),"atendimentos_detalhes":appointments,
        "vendas_detalhes":sales,"despesas":expense_rows}

@app.get("/api/financeiro/caixa-hoje")
def daily_cash(user=Depends(panel_user), data: date | None = None):
    local_timezone = app_timezone()
    selected_day = data or local_now().date()
    start = datetime.combine(selected_day, time.min, local_timezone)
    end = datetime.combine(selected_day + timedelta(days=1), time.min, local_timezone)
    params = (user["barbearia_id"], start, end)
    barber_id = user.get("barbeiro_id")
    barber_filter = ""
    if barber_id is not None:
        barber_filter = " AND a.barbeiro_id=%s"
        params += (barber_id,)
    rows = all_rows("""SELECT a.id,a.barbeiro_id,a.cliente_nome,a.servico,COALESCE(a.valor_recebido,a.preco) preco,
        b.nome barbeiro_nome,a.data_hora,(to_jsonb(a)->>'preco_original')::numeric AS preco_original,
        a.forma_pagamento,a.pagamento_pendente,COALESCE(a.pago_em,a.concluido_em) pago_em
        FROM agendamentos a JOIN barbeiros b ON b.id=a.barbeiro_id AND b.barbearia_id=a.barbearia_id
        WHERE a.barbearia_id=%s AND a.status IN ('concluido','realizado')
          AND (a.pagamento_pendente OR (a.forma_pagamento IS NOT NULL
            AND COALESCE(a.pago_em,a.concluido_em) >= %s AND COALESCE(a.pago_em,a.concluido_em) < %s))"""
        + barber_filter + " ORDER BY pago_em DESC NULLS LAST,a.data_hora DESC,a.id DESC", params)
    totals = dict.fromkeys(("pix", "dinheiro", "cartao"), Decimal("0"))
    received, outstanding = [], []
    for row in rows:
        if row["pagamento_pendente"]:
            outstanding.append(row)
        else:
            received.append(row)
            totals[row["forma_pagamento"]] += row["preco"]
    return {"data": selected_day, "recebido": sum(totals.values()), "por_forma": totals,
            "a_receber": sum((row["preco"] for row in outstanding), Decimal("0")),
            "recebimentos": received, "pendencias": outstanding}


def financial_filters(
    periodo: str = Query("mensal", pattern="^(mensal|anual|personalizado)$"),
    mes: int = Query(1, ge=1, le=12),
    ano: int | None = Query(None, ge=2020, le=2100),
    barbeiro_id: int | None = Query(None, ge=1),
    data_inicio: date | None = Query(None),
    data_fim: date | None = Query(None),
):
    return dict(periodo=periodo, mes=mes, ano=ano, barbeiro_id=barbeiro_id,
                data_inicio=data_inicio, data_fim=data_fim)


@app.get("/api/financeiro/resumo")
def financial_summary(filters=Depends(financial_filters), user=Depends(current_user)):
    return financial_data(user["barbearia_id"], **filters)


def financial_download(user, filters, builder, extension, media_type):
    require_plan(user, "profissional", "exportacoes")
    data = financial_data(user["barbearia_id"], **filters)
    suffix = str(data["ano"])
    if data["periodo"] == "personalizado":
        suffix = f"{filters['data_inicio']}-a-{filters['data_fim']}"
    elif data["periodo"] == "mensal":
        suffix += f"-{data['mes']:02d}"
    return Response(builder(data), media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="financeiro-{suffix}.{extension}"'
    })


@app.get("/api/financeiro/exportar.xlsx")
def export_financial_xlsx(filters=Depends(financial_filters), user=Depends(current_user)):
    return financial_download(user, filters, build_financial_xlsx, "xlsx",
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/financeiro/exportar.pdf")
def export_financial_pdf(filters=Depends(financial_filters), user=Depends(current_user)):
    return financial_download(user, filters, build_financial_pdf, "pdf", "application/pdf")


@app.get("/api/relatorios/dia")
def daily(data:date,user=Depends(current_user)):
    require_plan(user, "profissional", "relatorios")
    inicio = datetime.combine(data, datetime.min.time())
    fim = inicio + timedelta(days=1)
    return {"data":data,"total":one("SELECT COALESCE(SUM(preco),0) total,COUNT(*) cortes FROM agendamentos WHERE barbearia_id=%s AND data_hora>=%s AND data_hora<%s AND status IN ('concluido','realizado')",(user["barbearia_id"],inicio,fim)),"por_barbeiro":all_rows("SELECT b.nome,COUNT(a.id) cortes,COALESCE(SUM(a.preco),0) faturamento FROM barbeiros b LEFT JOIN agendamentos a ON a.barbeiro_id=b.id AND a.data_hora>=%s AND a.data_hora<%s AND a.status IN ('concluido','realizado') WHERE b.barbearia_id=%s GROUP BY b.id ORDER BY faturamento DESC",(inicio,fim,user["barbearia_id"]))}
@app.get("/api/relatorios/mes")
def monthly(mes:int,ano:int,user=Depends(current_user)):
    require_plan(user, "profissional", "relatorios")
    inicio = date(ano,mes,1)
    fim = date(ano+1,1,1) if mes == 12 else date(ano,mes+1,1)
    return all_rows("SELECT data_hora::date data,COALESCE(SUM(preco),0) total FROM agendamentos WHERE barbearia_id=%s AND data_hora>=%s AND data_hora<%s AND status IN ('concluido','realizado') GROUP BY 1 ORDER BY 1",(user["barbearia_id"],inicio,fim))
@app.get("/api/relatorios/periodo")
def period_report(periodo:str=Query("mensal",pattern="^(mensal|anual)$"),mes:int=Query(1,ge=1,le=12),ano:int=Query(...,ge=2020,le=2100),barbeiro_id:int|None=Query(None,ge=1),user=Depends(current_user)):
    require_plan(user, "profissional", "relatorios")
    if periodo == "anual":
        require_plan(user, "premium", "anual")
    inicio=date(ano,mes,1) if periodo=="mensal" else date(ano,1,1)
    fim=(date(ano+1,1,1) if mes==12 else date(ano,mes+1,1)) if periodo=="mensal" else date(ano+1,1,1)
    bucket="day" if periodo=="mensal" else "month"
    barber_filter = ""
    barber_params = ()
    if barbeiro_id is not None:
        barber = one("SELECT id FROM barbeiros WHERE id=%s AND barbearia_id=%s",(barbeiro_id,user["barbearia_id"]))
        if not barber:
            raise HTTPException(404,"Profissional não encontrado")
        barber_filter = " AND barbeiro_id=%s"
        barber_params = (barbeiro_id,)
    pontos=all_rows(f"""SELECT date_trunc('{bucket}',data_hora)::date periodo,
        COUNT(*) atendimentos,COALESCE(SUM(preco),0) faturamento
        FROM agendamentos WHERE barbearia_id=%s AND data_hora>=%s AND data_hora<%s
        AND status IN ('concluido','realizado'){barber_filter} GROUP BY 1 ORDER BY 1""",(user["barbearia_id"],inicio,fim,*barber_params))
    total=one("""SELECT COUNT(*) atendimentos,COALESCE(SUM(preco),0) faturamento,
        COALESCE(AVG(preco),0) ticket_medio FROM agendamentos
        WHERE barbearia_id=%s AND data_hora>=%s AND data_hora<%s
        AND status IN ('concluido','realizado')""" + barber_filter,(user["barbearia_id"],inicio,fim,*barber_params))
    por_barbeiro=all_rows("""SELECT b.nome,COUNT(a.id) cortes,COALESCE(SUM(a.preco),0) faturamento
        FROM barbeiros b LEFT JOIN agendamentos a ON a.barbeiro_id=b.id AND a.data_hora>=%s
        AND a.data_hora<%s AND a.status IN ('concluido','realizado')
        WHERE b.barbearia_id=%s""" + (" AND b.id=%s" if barbeiro_id is not None else "") + " GROUP BY b.id ORDER BY faturamento DESC,b.nome",(inicio,fim,user["barbearia_id"],*barber_params))
    melhor=max(pontos,key=lambda item:item["atendimentos"],default=None)
    return {"periodo":periodo,"inicio":inicio,"fim":fim,"total":total,"pontos":pontos,
        "melhor_periodo":melhor,"por_barbeiro":por_barbeiro}
@app.get("/api/relatorios/barbeiro/{barber_id}")
def barber_report(barber_id:int,user=Depends(current_user)):
    require_plan(user, "premium", "indicadores")
    return one("SELECT b.nome,b.comissao_percentual,COUNT(a.id) cortes,COALESCE(SUM(a.preco),0) faturamento,COALESCE(SUM(a.preco)*b.comissao_percentual/100,0) comissao FROM barbeiros b LEFT JOIN agendamentos a ON a.barbeiro_id=b.id AND a.status IN ('concluido','realizado') WHERE b.id=%s AND b.barbearia_id=%s GROUP BY b.id",(barber_id,user["barbearia_id"]))
@app.get("/api/relatorios/fidelidade")
def loyalty_report(user=Depends(current_user)):
    require_plan(user, "profissional", "fidelidade")
    return all_rows("SELECT *,10-(total_cortes%%10) cortes_para_premio FROM fidelidade_cliente WHERE barbearia_id=%s ORDER BY total_cortes DESC",(user["barbearia_id"],))

@app.post("/api/clientes", status_code=201)
def create_customer(data: CustomerCreate, user=Depends(panel_user)):
    row = one(r"""INSERT INTO clientes(barbearia_id,nome,telefone,email)
      SELECT %s,%s,%s,%s
      WHERE NOT EXISTS (
        SELECT 1 FROM clientes WHERE barbearia_id=%s
        AND regexp_replace(telefone, '[^0-9]', '', 'g') IN (%s,%s)
      )
      ON CONFLICT (barbearia_id,telefone) DO NOTHING
      RETURNING id,nome,telefone,email""",
      (user["barbearia_id"], data.nome, data.telefone, data.email,
       user["barbearia_id"], data.telefone, "55" + data.telefone))
    if not row:
        raise HTTPException(409, "Já existe um cliente com esse telefone nesta barbearia.")
    return row


@app.get("/api/clientes")
def customer_relationships(user=Depends(current_user)):
    return all_rows("""SELECT c.id,c.nome,c.telefone,c.email,c.total_visitas,c.total_gasto,
        c.ultima_visita,c.ultimo_servico,c.faltas,c.cancelamentos,c.whatsapp_autorizado,
        next_booking.id proximo_agendamento_id,next_booking.data_hora proximo_agendamento,
        next_booking.servico proximo_servico,next_booking.barbeiro_nome,
        next_booking.whatsapp_status
      FROM clientes c
      LEFT JOIN LATERAL (
        SELECT a.id,a.data_hora,a.servico,b.nome barbeiro_nome,a.whatsapp_status
        FROM agendamentos a JOIN barbeiros b ON b.id=a.barbeiro_id
        WHERE a.barbearia_id=c.barbearia_id AND a.cliente_telefone=c.telefone
          AND a.data_hora>=NOW() AND a.status IN ('agendado','confirmado','em_andamento')
        ORDER BY a.data_hora LIMIT 1
      ) next_booking ON TRUE
      WHERE c.barbearia_id=%s
      ORDER BY next_booking.data_hora NULLS LAST,c.ultima_visita DESC NULLS LAST,c.nome""",
      (user["barbearia_id"],))

@app.delete("/api/clientes/{client_id}")
def remove_customer(client_id:int,user=Depends(current_user)):
    row=one("""DELETE FROM clientes
      WHERE id=%s AND barbearia_id=%s
      RETURNING id,nome""",(client_id,user["barbearia_id"]))
    if not row: raise HTTPException(404,"Cliente não encontrado")
    return {"ok":True,"cliente":row}

@app.get("/api/public/barbearias/{slug}/fidelidade/{telefone}")
def loyalty(slug:str,telefone:str):
    raise HTTPException(403,"Para consultar sua fidelidade, entre em contato com a barbearia.")
@app.post("/api/fidelidade/registrar-corte")
def add_cut(data:Cut,user=Depends(current_user)):
    require_plan(user, "profissional", "fidelidade")
    return one("INSERT INTO fidelidade_cliente(barbearia_id,cliente_telefone,cliente_nome,total_cortes) VALUES(%s,%s,%s,1) ON CONFLICT(barbearia_id,cliente_telefone) DO UPDATE SET total_cortes=fidelidade_cliente.total_cortes+1,cliente_nome=EXCLUDED.cliente_nome RETURNING *",(user["barbearia_id"],data.cliente_telefone,data.cliente_nome))

@app.post("/api/whatsapp/enviar-lembranca")
def whatsapp_reminder(agendamento_id:int,background_tasks:BackgroundTasks,user=Depends(current_user)):
    require_plan(user, "profissional", "whatsapp")
    a=one("""UPDATE agendamentos SET whatsapp_autorizado=true,whatsapp_enviado=false,
        whatsapp_status='PENDENTE',whatsapp_erro=NULL,whatsapp_proxima_tentativa=NOW()
        WHERE id=%s AND barbearia_id=%s AND NOT whatsapp_enviado RETURNING id""",(agendamento_id,user['barbearia_id']))
    if not a: raise HTTPException(404,"Agendamento não encontrado")
    dispatch_whatsapp(background_tasks)
    return {"enfileirado":True,"agendamento_id":agendamento_id}

def _require_cron_secret(request: Request):
    expected=os.getenv("CRON_SECRET","").strip()
    provided=request.headers.get("authorization","")
    if not expected or not secrets.compare_digest(provided, f"Bearer {expected}"):
        raise HTTPException(401,"Acesso recusado")


def _process_trial_emails(now: datetime) -> dict:
    # Use calendar dates in Brasília. Vercel can invoke the job at any minute of the hour.
    zone = timezone(timedelta(hours=-3))
    today = now.astimezone(zone).date()
    midnight = datetime.combine(today, time.min, tzinfo=zone)
    shops = all_rows("""SELECT b.nome AS shop_name,b.stripe_customer_id,b.stripe_subscription_id,
            u.email,u.nome AS owner_name
        FROM barbearias b JOIN usuarios u ON u.id=b.usuario_id
        WHERE b.plano_ativo AND b.subscription_status='trialing'
          AND NOT b.subscription_cancel_at_period_end AND u.email_verificado
          AND NULLIF(TRIM(u.email),'') IS NOT NULL
          AND NULLIF(b.stripe_customer_id,'') IS NOT NULL AND NULLIF(b.stripe_subscription_id,'') IS NOT NULL
          AND ((b.subscription_current_period_end >= %s AND b.subscription_current_period_end < %s)
            OR (b.subscription_current_period_end >= %s AND b.subscription_current_period_end < %s))
        ORDER BY b.subscription_current_period_end""",
        tuple(midnight + timedelta(days=d) for d in (1, 2, 3, 4)))
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    for shop in shops:
        try:
            end = _unfunded_trial_end(shop)
            days = (end.astimezone(zone).date() - today).days if end else None
            if days not in (3, 1):
                counts["skipped"] += 1
                continue
            sent = send_trial_reminder(shop["email"], shop["owner_name"], shop["shop_name"],
                                       end.astimezone(zone), days, shop["stripe_subscription_id"])
            counts["sent" if sent else "failed"] += 1
        except Exception as error:
            logging.warning("Trial reminder failed (%s)", type(error).__name__)
            counts["failed"] += 1
    return counts


@app.get("/api/internal/billing/trial-emails", include_in_schema=False)
def process_trial_emails(request: Request):
    _require_cron_secret(request)
    counts = _process_trial_emails(datetime.now(timezone.utc))
    return JSONResponse(counts, status_code=502 if counts["failed"] else 200,
                        headers={"Cache-Control": "private, no-store"})


@app.get("/api/internal/whatsapp/processar",include_in_schema=False)
def process_whatsapp_queue(request:Request):
    _require_cron_secret(request)
    processed=0
    while processed < 10 and whatsapp_worker.process_next():
        processed+=1
    return {"processados":processed}

@app.get("/api/whatsapp/webhook")
def verify_whatsapp_webhook(
    mode: str = Query(default="", alias="hub.mode"),
    verify_token: str = Query(default="", alias="hub.verify_token"),
    challenge: str = Query(default="", alias="hub.challenge"),
):
    expected=os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN","")
    if mode != "subscribe" or not expected or not secrets.compare_digest(verify_token, expected):
        raise HTTPException(401,"Verificação do webhook recusada")
    return Response(content=challenge,media_type="text/plain")

@app.post("/api/whatsapp/webhook")
async def whatsapp_webhook(request:Request):
    body=await request.body()
    signature=request.headers.get("x-hub-signature-256","")
    if not verify_webhook_signature(body,signature,os.getenv("WHATSAPP_APP_SECRET","")):
        raise HTTPException(401,"Assinatura do webhook inválida")
    try: payload=json.loads(body)
    except json.JSONDecodeError: raise HTTPException(400,"Payload inválido")
    status_map={"sent":"ENVIADO","delivered":"ENTREGUE","read":"LIDO","failed":"FALHOU"}
    updated=0
    for entry in payload.get("entry",[]):
        for change in entry.get("changes",[]):
            for item in change.get("value",{}).get("statuses",[]):
                message_id=item.get("id"); status=status_map.get(item.get("status"))
                if not message_id or not status: continue
                error_title=((item.get("errors") or [{}])[0].get("title") or "")[:300] or None
                row=one("""UPDATE agendamentos SET whatsapp_status=%s,whatsapp_erro=%s
                    WHERE whatsapp_message_id=%s RETURNING id""",(status,error_title,message_id))
                updated+=bool(row)
    return {"recebido":True,"atualizados":updated}

@app.get("/agendar/{slug}",include_in_schema=False)
def booking_page(slug:str):
    return FileResponse(static/'cliente.html')

@app.get("/sitemap.xml",include_in_schema=False)
def sitemap():
    return FileResponse(static/'sitemap.xml',media_type="application/xml")

@app.get("/robots.txt",include_in_schema=False)
def robots():
    return FileResponse(static/'robots.txt',media_type="text/plain")

@app.get("/politica-de-privacidade",include_in_schema=False)
def privacy_policy():
    return FileResponse(static/'politica-de-privacidade.html')

@app.get("/termos-de-uso",include_in_schema=False)
def terms_of_use():
    return FileResponse(static/'termos-de-uso.html')

@app.get("/preview-design.html",include_in_schema=False)
def retired_preview_landing():
    return RedirectResponse("/", status_code=308)

@app.get("/",include_in_schema=False)
def landing_page():
    return FileResponse(static/'landing.html')

@app.get("/painel",include_in_schema=False)
def dashboard_page():
    return FileResponse(static/'index.html')

app.mount('/',StaticFiles(directory=static,html=True),name='frontend')
