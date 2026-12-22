"""Verify release 020 in a rolled-back temporary schema on the production DB."""
import os
from contextlib import nullcontext
from datetime import date, datetime
from unittest.mock import patch


def verify():
    import psycopg2
    from psycopg2.extras import RealDictCursor
    from app import main
    from app.schemas import LunchSchedule

    conn = psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=10, sslmode="require")
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL statement_timeout='8s'")
            cur.execute("SET LOCAL search_path=pg_temp,pg_catalog")
            cur.execute("""
              CREATE TEMP TABLE barbeiros(id int,barbearia_id int,ativo boolean,pausas_almoco jsonb DEFAULT '{}');
              CREATE TEMP TABLE horarios_funcionamento(barbearia_id int,dia_semana int,hora_inicio time,hora_fim time);
              CREATE TEMP TABLE servicos(id int,barbearia_id int,ativo boolean,duracao_minutos int);
              CREATE TEMP TABLE agendamentos(barbearia_id int,barbeiro_id int,data_hora timestamp,
                  duracao_minutos int,status text);
              INSERT INTO pg_temp.barbeiros(id,barbearia_id,ativo) VALUES(1,1,true),(2,1,true);
              INSERT INTO pg_temp.horarios_funcionamento VALUES (1,0,'09:00','19:00'),(1,1,'08:00','20:00');
              INSERT INTO pg_temp.servicos VALUES(1,1,true,40);
              INSERT INTO pg_temp.agendamentos VALUES(1,1,'2030-01-08 12:00',30,'confirmado');
            """)

            def all_rows(sql, args):
                cur.execute(sql, args)
                return cur.fetchall()

            def one(sql, args):
                cur.execute(sql, args)
                return cur.fetchone()

            owner = {"barbearia_id": 1, "perfil": "administrador"}
            with (patch.object(main, "db", lambda: nullcontext(cur)),
                  patch.object(main, "one", one), patch.object(main, "all_rows", all_rows),
                  patch.object(main, "local_now", lambda: datetime(2030, 1, 7, 7)),
                  patch.object(main, "resolve_public_shop", lambda slug: {"id": 1})):
                def change(ids, days, start=None, end=None):
                    return main.save_lunch(LunchSchedule(barbeiro_ids=ids, dias=days, inicio=start, fim=end), owner)

                def slots(day, barber):
                    d = date(2030, 1, day)
                    public = main.public_slots("fixture", d, barber, 1)["horarios"]
                    assert public == main.owner_slots(d, barber, 1, owner)["horarios"]
                    return public

                assert "12:00" in slots(7, 1)
                saved = change([1, 2], [0, 1], "12:00", "12:40")
                assert saved["reservas_existentes"] == 1
                for day, first, last in [(7, "09:00", "18:00"), (8, "08:00", "19:00")]:
                    hours = slots(day, 1)
                    assert hours[0] == first and hours[-1] == last
                    assert "12:40" in hours and not set(hours).intersection(["11:30", "12:00", "12:30"])
                change([2], [0], "13:00", "14:00")
                other = slots(7, 2)
                assert "12:00" in other and "13:00" not in other and "14:00" in other
                assert "12:00" not in slots(7, 1)
                change([1], [0])
                assert "12:00" in slots(7, 1) and "12:40" in slots(8, 1)
                assert one("SELECT count(*) AS n FROM pg_temp.agendamentos WHERE status='confirmado'", ())["n"] == 1
        conn.rollback()
        print("CF 020 PASS temporary schedules: public and panel, 40m, 60m, collisions, removal and rollback")
    finally:
        conn.close()


if __name__ == "__main__" and os.environ.get("VERCEL_ENV") == "production":
    try:
        if not __debug__:
            raise RuntimeError("verification requires assertions")
        verify()
    except Exception as exc:
        print("CF 020 failed", type(exc).__name__, getattr(exc, "pgcode", None))
        raise SystemExit(1) from None
