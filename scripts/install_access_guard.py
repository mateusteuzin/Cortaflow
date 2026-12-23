"""Install additive, server-only security tables. No user or booking writes."""
import os
from pathlib import Path

import psycopg2


def install(connection):
    sql = (Path(__file__).resolve().parents[1] / "sql/022_access_guard.sql").read_text("utf-8")
    with connection, connection.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='3s'")
        cur.execute("SET LOCAL statement_timeout='15s'")
        cur.execute(sql)
        cur.execute("SELECT user_id,seed,recovery,last_step,challenge,challenge_version,attempts,expires_at FROM cf_guard.factors LIMIT 0")
        cur.execute("SELECT bucket,hits,expires_at FROM cf_guard.limits LIMIT 0")


if __name__ == "__main__":
    try:
        connection = psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=10)
        try:
            install(connection)
        finally:
            connection.close()
    except Exception as exc:
        raise SystemExit("Access guard setup failed: " + type(exc).__name__) from None
