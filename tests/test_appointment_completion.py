import copy
import unittest
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.main import (app_timezone, appointment_payment_history, conclude_appointment,
                      record_completed_appointment, register_appointment_payment, update_appointment)
from app.schemas import Appointment, AppointmentCompletion, AppointmentPaymentUpdate, AppointmentUpdate, CompletedAppointment
from app.services.appointments import (
    AppointmentNotFoundError,
    InvalidAppointmentStatusError,
    PaymentCorrectionReasonError,
    complete_appointment,
    update_appointment_payment,
)
from app.security import current_user


ACTOR = {"id": 22, "nome": "Profissional Teste", "barbearia_id": 10, "barbeiro_id": 7}


def appointment(appointment_id=1, shop_id=10, status="agendado", phone="11999999999"):
    return {
        "id": appointment_id,
        "barbearia_id": shop_id,
        "barbeiro_id": 7,
        "cliente_nome": "Cliente Teste",
        "cliente_telefone": phone,
        "cliente_email": "cliente@example.com",
        "whatsapp_telefone": phone,
        "whatsapp_autorizado": True,
        "whatsapp_status": "PENDENTE",
        "whatsapp_proxima_tentativa": "agora",
        "status": status,
        "forma_pagamento": None,
        "pagamento_pendente": False,
        "pago_em": None,
        "valor_recebido": None,
        "servico": "Corte e barba",
        "preco": 75,
        "preco_original": None,
        "data_hora": "2026-07-22T10:00:00",
        "criado_em": "2026-07-20T10:00:00",
        "concluido_em": None,
        "atualizado_em": None,
    }


class FakeCursor:
    def __init__(self, state):
        self.state = state
        self.result = None

    def execute(self, sql, params=()):
        normalized = " ".join(sql.split())
        if normalized.startswith("SELECT * FROM agendamentos"):
            appointment_id, shop_id, *barber = params
            row = self.state["appointments"].get(appointment_id)
            self.result = copy.deepcopy(row) if (row and row["barbearia_id"] == shop_id
                                                 and (not barber or barber[0] == row["barbeiro_id"])) else None
        elif normalized.startswith("UPDATE clientes SET total_gasto"):
            delta, shop_id, history_shop, appointment_id = params
            client = next((h[-1] for h in self.state["history"] if h[:2] == (appointment_id, history_shop)
                           and len(h) == 11 and h[-1] is not None), None)
            for row in self.state["clients"]:
                if row["barbearia_id"] == shop_id and row["id"] == client:
                    row["total_gasto"] += delta
        elif normalized.startswith("UPDATE clientes SET"):
            price, visit, _, service, name, shop_id, phone = params
            row = next((item for item in self.state["clients"]
                        if item["barbearia_id"] == shop_id and item["telefone"] == phone), None)
            if row:
                row["total_visitas"] += 1
                row["total_gasto"] += price
                row["ultimo_servico"] = service
                row["nome"] = name
            self.result = row
        elif normalized.startswith("INSERT INTO fidelidade_cliente"):
            shop_id, phone, name = params
            row = next((item for item in self.state["loyalty"] if item["barbearia_id"] == shop_id and item["cliente_telefone"] == phone), None)
            if row:
                row["total_cortes"] += 1
                row["cliente_nome"] = name
            else:
                row = {"id": len(self.state["loyalty"]) + 1, "barbearia_id": shop_id, "cliente_telefone": phone, "cliente_nome": name, "total_cortes": 1}
                self.state["loyalty"].append(row)
            self.result = {"id": row["id"]}
        elif normalized.startswith("SELECT EXISTS"):
            shop_id, excluded_id, phone, statuses = params
            active = any(
                row["barbearia_id"] == shop_id
                and row["id"] != excluded_id
                and row.get("cliente_telefone") == phone
                and row["status"] in statuses
                for row in self.state["appointments"].values()
            )
            self.result = {"has_active": active}
        elif normalized.startswith("UPDATE agendamentos SET status='concluido'"):
            if self.state.get("fail_update"):
                raise RuntimeError("falha simulada no banco")
            payment_method, pending, amount, _, paid_at, received, visit, appointment_id, shop_id = params
            row = self.state["appointments"][appointment_id]
            if row["barbearia_id"] != shop_id:
                self.result = None
                return
            if "preco_original=" in normalized and row.get("preco_original") is None:
                row["preco_original"] = row["preco"]
            row.update({
                "status": "concluido",
                "preco": amount,
                "forma_pagamento": payment_method,
                "pagamento_pendente": pending,
                "pago_em": (row["pago_em"] or row["concluido_em"] or paid_at or self.state["now"]) if not pending else None,
                "valor_recebido": received,
                "cliente_email": None,
                "cliente_telefone": None,
                "whatsapp_telefone": None,
                "whatsapp_autorizado": False,
                "whatsapp_proxima_tentativa": None,
                "concluido_em": row.get("concluido_em") or visit or "agora",
                "atualizado_em": "agora",
            })
            if row["whatsapp_status"] not in ("ENVIADO", "ENTREGUE", "LIDO"):
                row["whatsapp_status"] = "ENCERRADO"
            self.result = copy.deepcopy(row)
        elif normalized.startswith("UPDATE agendamentos SET forma_pagamento="):
            method, price, amount, appointment_id, shop_id = params
            row = self.state["appointments"][appointment_id]
            if row["barbearia_id"] != shop_id:
                self.result = None
                return
            paid_at = (row["pago_em"] or row["concluido_em"]) if row["forma_pagamento"] else self.state["now"]
            if "preco_original=" in normalized and row.get("preco_original") is None:
                row["preco_original"] = row["preco"]
            row.update(forma_pagamento=method, pagamento_pendente=False, pago_em=paid_at, valor_recebido=amount, preco=price)
            self.result = copy.deepcopy(row)
        elif normalized.startswith("INSERT INTO agendamento_pagamento_historico"):
            if self.state.get("fail_history"):
                raise RuntimeError("falha simulada no histórico")
            self.state["history"].append(params)
        elif normalized.startswith("UPDATE fidelidade_cliente SET"):
            shop_id, phone = params
            for row in self.state["loyalty"]:
                if row["barbearia_id"] == shop_id and row["cliente_telefone"] == phone:
                    row["cliente_telefone"] = None
            self.result = None
        else:
            raise AssertionError(f"SQL não previsto no teste: {normalized}")

    def fetchone(self):
        return self.result


class FakeDatabase:
    def __init__(self, appointments, loyalty=None, fail_update=False):
        client_rows = {}
        for row in appointments:
            if row.get("cliente_telefone"):
                key = (row["barbearia_id"], row["cliente_telefone"])
                client_rows[key] = {
                    "id": len(client_rows)+1,
                    "barbearia_id": row["barbearia_id"],
                    "telefone": row["cliente_telefone"],
                    "nome": row["cliente_nome"],
                    "total_visitas": 0,
                    "total_gasto": 0,
                    "ultimo_servico": None,
                }
        self.state = {
            "appointments": {row["id"]: copy.deepcopy(row) for row in appointments},
            "loyalty": copy.deepcopy(loyalty or []),
            "clients": list(client_rows.values()),
            "fail_update": fail_update,
            "history": [],
            "now": "dia da conclusão",
        }

    @contextmanager
    def connection(self):
        snapshot = copy.deepcopy(self.state)
        try:
            yield FakeCursor(self.state)
        except Exception:
            self.state.clear()
            self.state.update(snapshot)
            raise


class AppointmentCompletionTests(unittest.TestCase):
    def record(self, database, method, when="2026-07-22T10:00", **fields):
        payload = CompletedAppointment(barbeiro_id=99, servico_id=4, cliente_nome="Cliente Teste",
                                       data_hora=when, forma_pagamento=method, **fields)
        user = {**ACTOR, "perfil": "barbeiro"}

        def insert(cur, data, shop_id):
            self.assertIs(cur.state, database.state)
            self.assertEqual(data.barbeiro_id, 7)
            self.assertEqual(data.cliente_telefone, "")
            self.assertFalse(data.whatsapp_autorizado)
            row = appointment(shop_id=shop_id, phone=None)
            row["data_hora"] = data.data_hora
            cur.state["appointments"][row["id"]] = row
            return row

        with patch("app.main.db", database.connection), patch("app.main._insert_appointment", side_effect=insert), \
             patch("app.main.local_now", return_value=datetime(2026, 7, 22, 14)):
            return record_completed_appointment(payload, user)

    def test_past_appointment_without_phone_records_payment_and_history(self):
        for method in ("pix", "dinheiro", "cartao", "pendente"):
            with self.subTest(method=method):
                database = FakeDatabase([])
                result = self.record(database, method)
                pending = method == "pendente"
                self.assertEqual(result["data_hora"], datetime(2026, 7, 22, 10))
                self.assertEqual(result["status"], "concluido")
                self.assertEqual(result["pagamento_pendente"], pending)
                self.assertEqual(result["pago_em"], None if pending else database.state["now"])
                self.assertEqual(result["valor_recebido"], None if pending else 75)
                self.assertEqual(database.state["history"][0][2:5],
                                 ("pendente", None, None) if pending else ("registrado", None, method))

    def test_future_appointment_is_rejected(self):
        database = FakeDatabase([])
        with self.assertRaises(HTTPException) as error:
            self.record(database, "pix", when="2026-07-22T15:00")
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(database.state["appointments"], {})

    def test_yesterdays_cut_uses_local_receipt_day_and_barber_scope(self):
        when = "2026-07-21T23:58"
        visit = datetime.fromisoformat(when).replace(tzinfo=app_timezone())
        for method, today in (("pix", False), ("cartao", True), ("pendente", False)):
            with self.subTest(method=method):
                database = FakeDatabase([])
                row = self.record(database, method, when=when, valor_final="30.25", recebido_hoje=today)
                self.assertEqual((row["preco_original"], row["preco"]), (75, Decimal("30.25")))
                self.assertEqual(row["concluido_em"], visit)
                self.assertEqual(row["barbeiro_id"], 7)
                if method == "pendente":
                    self.assertIsNone(row["valor_recebido"])
                    self.assertIsNone(row["pago_em"])
                    row = self.payment(database, "dinheiro")
                    self.assertEqual(row["pago_em"], database.state["now"])
                else:
                    self.assertEqual(row["pago_em"], database.state["now"] if today else visit)
                self.assertEqual(row["valor_recebido"], Decimal("30.25"))

    def test_value_override_is_restricted_to_valid_internal_payment_requests(self):
        for invalid in (-1, "1.005", "100000000", "NaN", "Infinity", True, "R$ 30,00"):
            with self.subTest(value=invalid), self.assertRaises(ValidationError):
                AppointmentCompletion(forma_pagamento="pix", valor_final=invalid)
        with self.assertRaises(ValidationError):
            Appointment(barbeiro_id=7, servico_id=4, cliente_nome="Teste", cliente_telefone="",
                        data_hora="2026-07-21T10:00", valor_final=30)
        with patch("app.main.one", return_value=appointment()), self.assertRaises(HTTPException) as error:
            update_appointment(1, AppointmentUpdate(valor_final=30), None, ACTOR)
        self.assertEqual(error.exception.status_code, 422)

    def test_service_update_cannot_overwrite_a_completed_price(self):
        for status in ("realizado", "concluido"):
            with self.subTest(status=status), patch("app.main.one", return_value=appointment(status=status)):
                with self.assertRaises(HTTPException) as error:
                    update_appointment(1, AppointmentUpdate(servico_id=4), None, ACTOR)
                self.assertEqual(error.exception.status_code, 409)

    def test_discount_records_full_payment_and_same_method_correction_is_audited(self):
        database = FakeDatabase([{**appointment(), "preco": 35}])
        with patch("app.services.appointments.db", database.connection):
            row = conclude_appointment(1, AppointmentCompletion(forma_pagamento="pix", valor_final=30), ACTOR)["agendamento"]
            self.assertEqual((row["preco_original"], row["preco"], row["valor_recebido"]), (35, 30, 30))
            self.assertFalse(row["pagamento_pendente"])
            self.assertEqual(database.state["clients"][0]["total_gasto"], 30)
            self.assertEqual(database.state["history"][0][8:10], (35, 30))
            # A repetição da conclusão não pode substituir a transação inicial.
            retry = conclude_appointment(1, AppointmentCompletion(forma_pagamento="pix", valor_final=35), ACTOR)
            self.assertEqual(retry["agendamento"], row)
            change = AppointmentPaymentUpdate(forma_pagamento="pix", valor_final="32.50")
            with self.assertRaises(HTTPException) as error:
                register_appointment_payment(1, change, ACTOR)
            self.assertEqual(error.exception.status_code, 422)
            change.motivo = "Conferência"
            database.state["now"] = "outro dia"
            updated = register_appointment_payment(1, change, ACTOR)["agendamento"]
            self.assertEqual(updated["pago_em"], row["pago_em"])
            self.assertEqual(updated["preco_original"], 35)
            self.assertEqual(updated["preco"], Decimal("32.50"))
            self.assertEqual(updated["valor_recebido"], Decimal("32.50"))
            self.assertEqual(database.state["clients"][0]["total_gasto"], Decimal("32.50"))
            register_appointment_payment(1, change, ACTOR)
            self.assertEqual(len(database.state["history"]), 2)
            self.assertEqual(database.state["history"][1][2:5], ("corrigido", "pix", "pix"))
            self.assertEqual(database.state["history"][1][7:10], ("Conferência", 30, Decimal("32.50")))

    def test_pending_price_can_change_at_receipt_without_counting_a_second_visit(self):
        database = FakeDatabase([appointment()])
        self.complete(database, payment_method="pendente")
        with patch("app.services.appointments.db", database.connection):
            update = AppointmentPaymentUpdate(forma_pagamento="dinheiro", valor_final=0)
            result = register_appointment_payment(1, update, ACTOR)["agendamento"]
        self.assertEqual(result["preco"], 0)
        self.assertEqual(result["valor_recebido"], 0)
        self.assertFalse(result["pagamento_pendente"])
        self.assertEqual(database.state["clients"][0]["total_visitas"], 1)
        self.assertEqual(database.state["clients"][0]["total_gasto"], 0)

    def test_before_migration_unchanged_price_still_works_and_adjustments_fail_closed(self):
        old = appointment()
        old.pop("preco_original")
        database = FakeDatabase([old])
        with patch("app.services.appointments.db", database.connection):
            with self.assertRaises(HTTPException) as error:
                conclude_appointment(1, AppointmentCompletion(forma_pagamento="pix", valor_final=30), ACTOR)
            self.assertEqual(error.exception.status_code, 503)
            self.assertEqual(database.state["history"], [])
            self.assertEqual(self.complete(database)["preco"], 75)
            self.assertEqual(len(database.state["history"][0]), 8)

    def test_history_failure_rolls_back_the_new_appointment(self):
        database = FakeDatabase([])
        database.state["fail_history"] = True
        with self.assertRaisesRegex(RuntimeError, "histórico"):
            self.record(database, "pix")
        self.assertEqual(database.state["appointments"], {})

    def complete(self, database, appointment_id=1, shop_id=10, payment_method="pix"):
        with patch("app.services.appointments.db", database.connection):
            return complete_appointment(appointment_id, shop_id, payment_method, actor=ACTOR)

    def payment(self, database, method, reason=None, barber_id=7):
        with patch("app.services.appointments.db", database.connection):
            return update_appointment_payment(1, 10, method, actor=ACTOR, barber_id=barber_id, reason=reason)

    def test_valid_completion_removes_email_and_phone(self):
        database = FakeDatabase([appointment()])
        result = self.complete(database)
        self.assertEqual(result["status"], "concluido")
        self.assertEqual(result["forma_pagamento"], "pix")
        self.assertIsNone(result["cliente_email"])
        self.assertIsNone(result["cliente_telefone"])
        self.assertIsNone(result["whatsapp_telefone"])

    def test_pending_appointment_keeps_contacts_until_completion(self):
        database = FakeDatabase([appointment(status="agendado")])
        stored = database.state["appointments"][1]
        self.assertEqual(stored["cliente_email"], "cliente@example.com")
        self.assertEqual(stored["cliente_telefone"], "11999999999")

    def test_cancelled_appointment_keeps_contacts(self):
        database = FakeDatabase([appointment(status="cancelado")])
        with self.assertRaises(InvalidAppointmentStatusError):
            self.complete(database)
        self.assertEqual(database.state["appointments"][1]["cliente_email"], "cliente@example.com")

    def test_missing_appointment_returns_domain_error(self):
        database = FakeDatabase([])
        with self.assertRaises(AppointmentNotFoundError):
            self.complete(database, appointment_id=999)

    def test_duplicate_completion_is_idempotent(self):
        database = FakeDatabase([appointment()])
        self.complete(database)
        second = self.complete(database, payment_method="cartao")
        self.assertEqual(second["status"], "concluido")
        self.assertEqual(second["forma_pagamento"], "pix")
        self.assertEqual(database.state["loyalty"][0]["total_cortes"], 1)
        self.assertEqual(len(database.state["history"]), 1)

    def test_pending_payment_can_be_received_later_and_corrected_with_audit(self):
        database = FakeDatabase([appointment()])
        result = self.complete(database, payment_method="pendente")
        self.assertEqual(result["status"], "concluido")
        self.assertTrue(result["pagamento_pendente"])
        self.assertIsNone(result["forma_pagamento"])
        self.assertIsNone(result["pago_em"])
        self.assertIsNone(result["valor_recebido"])

        database.state["now"] = "dia do pagamento"
        self.assertEqual(self.payment(database, "pix")["pago_em"], "dia do pagamento")
        with self.assertRaises(PaymentCorrectionReasonError):
            self.payment(database, "cartao")

        database.state["now"] = "dia da correção"
        database.state["appointments"][1]["preco"] = 80
        result = self.payment(database, "cartao", "Confirmei no terminal")
        self.assertFalse(result["pagamento_pendente"])
        self.assertEqual(result["pago_em"], "dia do pagamento")
        self.assertEqual(result["valor_recebido"], 75)
        self.assertEqual(self.payment(database, "cartao"), result)
        self.assertEqual(database.state["history"], [
            (1, 10, "pendente", None, None, 22, "Profissional Teste", None, 75, 75, 1),
            (1, 10, "registrado", None, "pix", 22, "Profissional Teste", None, 75, 75, None),
            (1, 10, "corrigido", "pix", "cartao", 22, "Profissional Teste", "Confirmei no terminal", 75, 75, None),
        ])

    def test_barber_cannot_change_coworkers_payment_and_open_visit_cannot_receive_payment(self):
        database = FakeDatabase([appointment()])
        with self.assertRaises(InvalidAppointmentStatusError):
            self.payment(database, "pix")
        self.complete(database, payment_method="pendente")
        with self.assertRaises(AppointmentNotFoundError):
            self.payment(database, "pix", barber_id=8)
        self.assertTrue(database.state["appointments"][1]["pagamento_pendente"])

    def test_failed_audit_write_does_not_change_receivables(self):
        database = FakeDatabase([appointment()])
        self.complete(database, payment_method="pendente")
        database.state["fail_history"] = True
        with self.assertRaises(RuntimeError):
            self.payment(database, "pix")
        self.assertTrue(database.state["appointments"][1]["pagamento_pendente"])
        self.assertIsNone(database.state["appointments"][1]["forma_pagamento"])

    def test_business_and_audit_data_are_preserved(self):
        database = FakeDatabase([appointment()])
        result = self.complete(database)
        for field in ("id", "barbeiro_id", "cliente_nome", "data_hora", "servico", "preco", "criado_em"):
            self.assertEqual(result[field], appointment()[field])

    def test_transaction_failure_rolls_back_every_change(self):
        original = appointment()
        database = FakeDatabase([original], fail_update=True)
        with self.assertRaises(RuntimeError):
            self.complete(database)
        self.assertEqual(database.state["appointments"][1], original)
        self.assertEqual(database.state["loyalty"], [])

    def test_global_contact_is_kept_when_another_active_appointment_exists(self):
        phone = "11999999999"
        database = FakeDatabase(
            [appointment(), appointment(2, status="confirmado", phone=phone)],
            [{"id": 1, "barbearia_id": 10, "cliente_telefone": phone, "cliente_nome": "Cliente Teste", "total_cortes": 2}],
        )
        self.complete(database)
        self.assertEqual(database.state["loyalty"][0]["cliente_telefone"], phone)
        self.assertEqual(database.state["appointments"][2]["cliente_telefone"], phone)

    def test_other_shop_cannot_complete_appointment(self):
        database = FakeDatabase([appointment(shop_id=10)])
        with self.assertRaises(AppointmentNotFoundError):
            self.complete(database, shop_id=99)
        self.assertEqual(database.state["appointments"][1]["status"], "agendado")

    def test_unauthenticated_user_is_rejected(self):
        with self.assertRaises(HTTPException) as captured:
            current_user(None)
        self.assertEqual(captured.exception.status_code, 401)

    def test_api_response_never_returns_old_contacts(self):
        completed = appointment(status="concluido", phone=None)
        completed["cliente_email"] = None
        with patch("app.main.complete_appointment", return_value=completed) as complete:
            response = conclude_appointment(1, AppointmentCompletion(forma_pagamento="dinheiro"), ACTOR)
        complete.assert_called_once_with(1, 10, "dinheiro", actor=ACTOR, barber_id=7, final_price=None)
        self.assertIsNone(response["agendamento"]["cliente_email"])
        self.assertIsNone(response["agendamento"]["cliente_telefone"])
        self.assertIn("dados de contato removidos", response["message"])

    def test_blank_correction_reason_is_rejected_by_payment_endpoint(self):
        with patch("app.main.update_appointment_payment", side_effect=PaymentCorrectionReasonError) as update:
            with self.assertRaises(HTTPException) as captured:
                register_appointment_payment(1, AppointmentPaymentUpdate(forma_pagamento="dinheiro", motivo=" "), ACTOR)
        self.assertEqual(captured.exception.status_code, 422)
        update.assert_called_once_with(1, 10, "dinheiro", actor=ACTOR, barber_id=7, reason="", final_price=None)

    def test_history_lookup_limits_barber_to_their_own_appointments(self):
        with patch("app.main.all_rows", return_value=[]) as rows:
            with self.assertRaises(HTTPException) as captured:
                appointment_payment_history(1, ACTOR)
        self.assertEqual(captured.exception.status_code, 404)
        query, params = rows.call_args.args
        self.assertIn("a.barbeiro_id=%s", query)
        self.assertEqual(params, (1, 10, 7))


if __name__ == "__main__":
    unittest.main()
