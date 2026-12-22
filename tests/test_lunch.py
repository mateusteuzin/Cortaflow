from datetime import datetime, time
from unittest.mock import MagicMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError

from app import main
from app.schemas import Appointment, AppointmentUpdate, CompletedAppointment, LunchSchedule


MONDAY = datetime(2030, 1, 7, 11, 30)
SHOP = {"barbearia_id": 7, "perfil": "administrador"}
PAUSE = {"0": {"inicio": "12:00", "fim": "12:40"}}


def slots(duration, schedule=PAUSE, busy=()):
    hours = {"hora_inicio": time(8), "hora_fim": time(20), "schedules": [schedule]}
    with patch.object(main, "one", return_value=hours), patch.object(main, "all_rows", return_value=busy), \
            patch.object(main, "local_now", return_value=MONDAY.replace(hour=7)):
        return main.available(7, MONDAY.date(), 3, duration)


def test_lunch_respects_duration_edges_and_regular_grid():
    standard = slots(30)
    assert "11:30" in standard
    assert "11:30" not in slots(40)
    assert "12:00" not in standard and "12:30" not in standard
    assert "12:40" in standard and "13:00" in standard
    assert standard[0] == "08:00" and standard[-1] == "19:30"
    assert "12:40" not in slots(40, busy=[{"data_hora": MONDAY.replace(hour=13, minute=0), "duracao_minutos": 30}])
    assert "12:30" in slots(40, {})
    assert "12:30" in slots(40, {"1": PAUSE["0"]})
    hour = slots(40, {"0": {"inicio": "12:00", "fim": "13:00"}})
    assert "12:40" not in hour and hour.count("13:00") == 1


def test_manual_booking_checks_actual_service_but_allows_past_records():
    cur = MagicMock()
    service = {"id": 1, "nome": "Corte", "preco": 30, "duracao_minutos": 40, "pausas_almoco": PAUSE}
    cur.fetchone.side_effect = [service, service, {"id": 34}]
    data = dict(barbeiro_id=3, servico_id=1, cliente_nome="Teste", cliente_telefone="",
                data_hora=MONDAY, duracao_minutos=15)
    with pytest.raises(HTTPException) as error:
        main._insert_appointment(cur, Appointment(**data), 7)
    assert error.value.status_code == 409 and cur.execute.call_count == 1
    completed = CompletedAppointment(**data, forma_pagamento="dinheiro")
    assert main._insert_appointment(cur, completed, 7)["id"] == 34


def test_rescheduling_into_lunch_rejected():
    before = dict(id=1, barbeiro_id=3, status="agendado", duracao_minutos=40, data_hora=MONDAY.replace(hour=10))
    with patch.object(main, "one", return_value=before), patch.object(main, "db") as db:
        cur = db.return_value.__enter__.return_value
        cur.fetchone.return_value = {"pausas_almoco": PAUSE}
        with pytest.raises(HTTPException) as error:
            main.update_appointment(1, AppointmentUpdate(data_hora=MONDAY), BackgroundTasks(), SHOP)
        assert error.value.status_code == 409 and cur.execute.call_count == 1


def test_invalid_breaks_and_cross_shop_request():
    data = dict(barbeiro_ids=[3, 4], dias=[0], inicio="12:00", fim="13:00")
    with pytest.raises(ValidationError):
        LunchSchedule(**{**data, "dias": [7]})
    with pytest.raises(HTTPException) as error:
        main.save_lunch(LunchSchedule(**{**data, "fim": "11:30"}), SHOP)
    assert error.value.status_code == 422
    with patch.object(main, "db") as db:
        cur = db.return_value.__enter__.return_value
        cur.fetchall.side_effect = [[], [{"dia_semana": 0}], [{"id": 3}]]
        for status in (422, 404):
            with pytest.raises(HTTPException) as error:
                main.save_lunch(LunchSchedule(**data), SHOP)
            assert error.value.status_code == status
        assert all("UPDATE barbeiros" not in call.args[0] for call in cur.execute.call_args_list)
