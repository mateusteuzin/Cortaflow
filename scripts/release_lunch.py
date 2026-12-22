"""One-time production release gate. No changes to hours or appointments."""
import os
from pathlib import Path


def apply():
    import psycopg2

    sql = (Path(__file__).resolve().parents[1] / "sql" / "020_pausas_almoco.sql").read_text("utf-8")
    conn = psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=10, sslmode="require")
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '3s'")
            cur.execute("SET LOCAL statement_timeout = '10s'")
            cur.execute("SET LOCAL search_path = public, pg_catalog")
            cur.execute("""SELECT EXISTS (SELECT 1 FROM public.barbearias s
                JOIN public.barbeiros b ON s.id=b.barbearia_id
                WHERE s.slug='blackbarber' AND b.ativo)
                AND to_regclass('public.horarios_funcionamento') IS NOT NULL
                AND to_regclass('public.agendamentos') IS NOT NULL""")
            if not cur.fetchone()[0]:
                raise RuntimeError("unexpected schema")
            cur.execute("""SELECT dia_semana, hora_inicio, hora_fim FROM public.horarios_funcionamento h
                JOIN public.barbearias s ON s.id=h.barbearia_id
                WHERE s.slug='blackbarber' ORDER BY dia_semana""")
            print("CF hours", " ".join(f"{d}:{a:%H%M}-{b:%H%M}" for d,a,b in cur.fetchall()))
            cur.execute(sql)
            cur.execute("""SELECT EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema='public' AND table_name='barbeiros'
                AND column_name='pausas_almoco' AND data_type='jsonb' AND is_nullable='NO')
                AND NOT EXISTS (SELECT 1 FROM public.barbeiros WHERE jsonb_typeof(pausas_almoco)<>'object')""")
            if not cur.fetchone()[0]:
                raise RuntimeError("invalid migration")
        print("CF 020 committed")
    finally:
        conn.close()


if __name__ == "__main__" and os.environ.get("VERCEL_ENV") == "production":
    try:
        apply()
    except Exception as exc:
        print("CF 020 stopped", type(exc).__name__, getattr(exc, "pgcode", None))
        raise SystemExit(1) from None
