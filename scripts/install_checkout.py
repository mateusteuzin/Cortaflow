"""Apply migration 023 to the CortaFlow production database during a release."""
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import psycopg2
from psycopg2.extras import RealDictCursor

from app.services.appointments import complete_saved_appointment

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_schema(cur):
    cur.execute("SELECT preco_original FROM public.agendamentos LIMIT 0")
    cur.execute("SELECT valor_anterior,valor_novo,cliente_id FROM public.agendamento_pagamento_historico LIMIT 0")
    cur.execute("""SELECT conname FROM pg_catalog.pg_constraint
        WHERE conrelid = 'public.agendamento_pagamento_historico'::regclass
        AND conname IN ('historico_pagamento_alteracao_check','agendamento_pagamento_historico_check')
        AND convalidated""")
    require([r['conname'] for r in cur.fetchall()] == ['historico_pagamento_alteracao_check'], 'constraint')


def verify_checkout(cur):
    # No real rows, sequences, triggers or contacts. Application SQL can only
    # resolve the disposable copies in this transaction.
    cur.execute('SET LOCAL search_path = pg_temp, pg_catalog')
    cur.execute('CREATE TEMP TABLE agendamentos (LIKE public.agendamentos INCLUDING CONSTRAINTS INCLUDING DEFAULTS) ON COMMIT DROP')
    cur.execute('''CREATE TEMP TABLE agendamento_pagamento_historico
        (LIKE public.agendamento_pagamento_historico INCLUDING CONSTRAINTS INCLUDING DEFAULTS) ON COMMIT DROP''')
    cur.execute('ALTER TABLE pg_temp.agendamento_pagamento_historico ALTER COLUMN id SET DEFAULT -1')
    cur.execute('ALTER TABLE pg_temp.agendamento_pagamento_historico ALTER COLUMN criado_em SET DEFAULT now()')
    tz = timezone(timedelta(hours=-3))
    day = (datetime.now(tz) - timedelta(days=1)).replace(hour=10, minute=20, second=0, microsecond=0)
    cur.execute("""INSERT INTO pg_temp.agendamentos
        (id,barbearia_id,barbeiro_id,servico_id,servico,duracao_minutos,cliente_nome,data_hora,preco,status,observacoes,
         whatsapp_autorizado,whatsapp_enviado,whatsapp_status,pagamento_pendente)
        VALUES(-1,-1,-1,-1,'Corte',40,'Teste',%s,35,'agendado','',false,false,'PENDENTE',false) RETURNING *""",
        (day.replace(tzinfo=None),))
    row = complete_saved_appointment(cur, cur.fetchone(), "pix", actor={"id":-1,"nome":"Teste"},
                                     final_price=Decimal("30.00"), visit_at=day)
    require(row["preco_original"] == 35 and row["valor_recebido"] == row["preco"] == 30
            and row["pago_em"] == day and row["status"] == "concluido", "amount or date")
    cur.execute("SELECT valor_anterior,valor_novo FROM pg_temp.agendamento_pagamento_historico")
    require(cur.fetchone() == {"valor_anterior":35,"valor_novo":30}, "history")


def install():
    url = os.environ["DATABASE_URL"].strip()
    host = urlsplit(url).hostname or ''
    require(os.getenv("VERCEL_ENV") == "production" and
            (host.endswith(".pooler.supabase.com") or host.endswith(".supabase.co")), "target")
    conn = psycopg2.connect(url, connect_timeout=10)
    try:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL lock_timeout='3s'")
            cur.execute("SET LOCAL statement_timeout='15s'")
            cur.execute("SELECT 1 FROM public.barbearias WHERE slug='blackbarber' LIMIT 1")
            require(cur.fetchone(), "shop")
            cur.execute("SELECT pago_em,valor_recebido,pagamento_pendente FROM public.agendamentos LIMIT 0")
            cur.execute("SELECT forma_anterior,forma_nova,motivo FROM public.agendamento_pagamento_historico LIMIT 0")
            cur.execute("SELECT id FROM public.clientes LIMIT 0")
            cur.execute("""SELECT 1 FROM pg_catalog.pg_constraint
                WHERE conrelid='public.agendamento_pagamento_historico'::regclass
                AND conname='historico_pagamento_alteracao_check'""")
            if not cur.fetchone():
                cur.execute((ROOT / "sql/023_appointment_final_price.sql").read_text("utf8"))
            verify_schema(cur)
        print("CF023 schema committed")
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL statement_timeout='12s'")
            verify_schema(cur)
            verify_checkout(cur)
        print("CF023 verified: temporary tables, 35 to 30, previous day, Pix and history")
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        install()
    except Exception as exc:
        reason = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        if isinstance(exc, psycopg2.Error):
            reason += " " + str(exc.pgcode) + " " + str(exc.diag.column_name)
        raise SystemExit("CF023 failed: " + reason) from None
