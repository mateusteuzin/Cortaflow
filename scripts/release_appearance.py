"""One-time production migration for booking colors. No customer or appointment writes."""
import os
from pathlib import Path


def migrate():
    import psycopg2
    from psycopg2.extensions import parse_dsn

    dsn = os.environ["DATABASE_URL"]
    host = parse_dsn(dsn).get("host", "").lower()
    if not host.endswith((".pooler.supabase.com", ".supabase.co")):
        raise RuntimeError("unexpected provider")
    sql = (Path(__file__).resolve().parents[1] / "sql/021_booking_appearance.sql").read_text("utf-8")
    conn = psycopg2.connect(dsn, connect_timeout=10, sslmode="require")
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout='2s'")
            cur.execute("SET LOCAL statement_timeout='10s'")
            cur.execute("SET LOCAL search_path=pg_catalog, public")
            cur.execute("""SELECT EXISTS (SELECT 1 FROM public.barbearias s
                JOIN public.barbeiros b ON b.barbearia_id=s.id
                WHERE s.slug='blackbarber' AND b.ativo AND b.pausas_almoco IS NOT NULL)
                AND to_regclass('public.agendamentos') IS NOT NULL""")
            if not cur.fetchone()[0]:
                raise RuntimeError("unexpected schema")
            cur.execute(sql)
            cur.execute("""SELECT count(*)=2 FROM information_schema.columns
                WHERE table_schema='public' AND table_name='barbearias'
                AND column_name IN ('booking_theme','booking_mode')
                AND data_type='text' AND is_nullable='NO'""")
            if not cur.fetchone()[0]:
                raise RuntimeError("incomplete migration")
            cur.execute("""SELECT booking_theme IS NOT NULL AND booking_mode IS NOT NULL
                FROM public.barbearias WHERE slug='blackbarber'""")
            if not cur.fetchone()[0]:
                raise RuntimeError("missing settings")
            cur.execute("""CREATE TEMP TABLE cf_theme_check (LIKE public.barbearias
                INCLUDING DEFAULTS INCLUDING CONSTRAINTS) ON COMMIT DROP""")
            cur.execute("""SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conrelid='pg_temp.cf_theme_check'::regclass AND contype='c'""")
            constraints = [expr for _, expr in cur.fetchall()
                           if 'booking_theme' in expr or 'booking_mode' in expr]
            if len(constraints) != 2:
                raise RuntimeError("missing constraints")
            from psycopg2 import sql as pgsql
            cur.execute("""SELECT attname FROM pg_attribute
                WHERE attrelid='pg_temp.cf_theme_check'::regclass AND attnum>0
                AND attname NOT IN ('booking_theme','booking_mode') AND NOT attisdropped""")
            drop = [pgsql.SQL("DROP COLUMN {}").format(pgsql.Identifier(col)) for col, in cur.fetchall()]
            cur.execute(pgsql.SQL("ALTER TABLE pg_temp.cf_theme_check ") + pgsql.SQL(", ").join(drop))
            cur.execute("INSERT INTO pg_temp.cf_theme_check DEFAULT VALUES RETURNING booking_theme, booking_mode")
            if cur.fetchone() != ("fluxo", "light"):
                raise RuntimeError("unexpected defaults")
            for theme in ("fluxo","jade","noite","ambar","iris","rosa","terra","lima","#234567"):
                for mode in ("light","dark","auto"):
                    cur.execute("""UPDATE pg_temp.cf_theme_check SET booking_theme=%s,booking_mode=%s
                        RETURNING booking_theme,booking_mode""", (theme,mode))
                    if cur.fetchone() != (theme,mode):
                        raise RuntimeError("temporary theme check failed")
        print("CF 021 committed: Supabase, BlackBarber, columns, constraints and 27 temporary combinations verified")
    finally:
        conn.close()


if __name__ == "__main__" and os.environ.get("VERCEL_ENV") == "production":
    try:
        migrate()
    except Exception as exc:
        print("CF 021 stopped", type(exc).__name__, getattr(exc, "pgcode", None))
        raise SystemExit(1) from None
