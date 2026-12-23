from datetime import datetime
from decimal import Decimal

from ..database import db


class AppointmentNotFoundError(Exception):
    pass


class InvalidAppointmentStatusError(Exception):
    pass


class PaymentCorrectionReasonError(Exception):
    pass


class PaymentSchemaRequiredError(Exception):
    pass


ACTIVE_STATUSES = ("agendado", "confirmado", "em_andamento")
COMPLETED_STATUSES = ("concluido", "realizado")


def _locked_appointment(cur, appointment_id, shop_id, barber_id):
    barber_filter = " AND barbeiro_id=%s" if barber_id is not None else ""
    params = (appointment_id, shop_id) if barber_id is None else (appointment_id, shop_id, barber_id)
    cur.execute(
        "SELECT * FROM agendamentos WHERE id=%s AND barbearia_id=%s" + barber_filter + " FOR UPDATE",
        params,
    )
    appointment = cur.fetchone()
    if not appointment:
        raise AppointmentNotFoundError
    return appointment


def _payment_values(appointment, final_price):
    previous = appointment.get("valor_recebido")
    if previous is None:
        previous = appointment["preco"]
    amount = previous if final_price is None else final_price
    # A coluna e os campos de auditoria são criados juntos na migração 023.
    # Até lá, nunca aplicar um desconto sem preservar o valor anterior.
    if amount != previous and "preco_original" not in appointment:
        raise PaymentSchemaRequiredError
    return previous, amount


def _write_payment_history(cur, appointment, action, previous, method, actor,
                           old_price, new_price, reason=None, client_id=None):
    fields = "agendamento_id,barbearia_id,acao,forma_anterior,forma_nova,usuario_id,usuario_nome,motivo"
    params = (appointment["id"], appointment["barbearia_id"], action, previous, method,
              actor["id"], actor["nome"], reason)
    if "preco_original" in appointment:
        fields += ",valor_anterior,valor_novo,cliente_id"
        params += (old_price, new_price, client_id)
    cur.execute(
        f"INSERT INTO agendamento_pagamento_historico({fields}) VALUES({','.join(['%s'] * len(params))})",
        params,
    )


def complete_appointment(appointment_id: int, shop_id: int, payment_method: str,
                         *, actor: dict, barber_id: int | None = None,
                         final_price: Decimal | None = None) -> dict:
    """Conclui e anonimiza um agendamento da barbearia em uma transação."""
    with db() as cur:
        appointment = _locked_appointment(cur, appointment_id, shop_id, barber_id)
        return complete_saved_appointment(cur, appointment, payment_method, actor=actor, final_price=final_price)


def complete_saved_appointment(cur, appointment: dict, payment_method: str, *, actor: dict,
                               final_price: Decimal | None = None, visit_at: datetime | None = None,
                               received_today: bool = False) -> dict:
    """Conclui um agendamento inserido ou bloqueado na transação atual."""
    appointment_id = appointment["id"]
    shop_id = appointment["barbearia_id"]
    current_status = appointment["status"]
    if current_status == "cancelado":
        raise InvalidAppointmentStatusError
    if current_status in COMPLETED_STATUSES:
        return appointment

    phone = appointment.get("cliente_telefone")
    previous_method = appointment.get("forma_pagamento")
    previous_price, amount = _payment_values(appointment, final_price)
    if previous_method and amount != previous_price:
        raise InvalidAppointmentStatusError
    pending = payment_method == "pendente" and previous_method is None
    method = previous_method or (None if pending else payment_method)
    paid_at = None if received_today else visit_at
    client_id = None

    # O cadastro do cliente e a fidelidade precisam do telefone antes da anonimização.
    if phone:
        cur.execute(
            """UPDATE clientes SET total_visitas=total_visitas+1,
                total_gasto=total_gasto+%s,
                ultima_visita=GREATEST(ultima_visita,COALESCE(%s,NOW())),
                ultimo_servico=CASE WHEN ultima_visita > COALESCE(%s,NOW()) THEN ultimo_servico ELSE %s END,
                nome=%s,atualizado_em=NOW()
            WHERE barbearia_id=%s AND telefone=%s RETURNING id""",
            (amount, visit_at, visit_at, appointment.get("servico"),
             appointment["cliente_nome"], shop_id, phone),
        )
        client = cur.fetchone()
        client_id = client["id"] if client else None
        cur.execute(
            """INSERT INTO fidelidade_cliente(
                barbearia_id,cliente_telefone,cliente_nome,total_cortes
            ) VALUES(%s,%s,%s,1)
            ON CONFLICT(barbearia_id,cliente_telefone) DO UPDATE SET
                total_cortes=fidelidade_cliente.total_cortes+1,
                cliente_nome=EXCLUDED.cliente_nome
            RETURNING id""",
            (shop_id, phone, appointment["cliente_nome"]),
        )
        cur.fetchone()

    has_active = False
    if phone:
        cur.execute(
            """SELECT EXISTS(
                SELECT 1 FROM agendamentos
                WHERE barbearia_id=%s AND id<>%s AND cliente_telefone=%s
                  AND status=ANY(%s)
            ) AS has_active""",
            (shop_id, appointment_id, phone, list(ACTIVE_STATUSES)),
        )
        has_active = cur.fetchone()["has_active"]

    preserve_price = "preco_original=COALESCE(preco_original,preco)," if "preco_original" in appointment else ""
    cur.execute(
        f"""UPDATE agendamentos SET
            status='concluido',
            forma_pagamento=%s,
            pagamento_pendente=%s,
            {preserve_price}
            preco=%s,
            pago_em=CASE WHEN NOT %s THEN COALESCE(pago_em,concluido_em,%s,NOW()) END,
            valor_recebido=%s,
            cliente_email=NULL,
            cliente_telefone=NULL,
            whatsapp_telefone=NULL,
            whatsapp_autorizado=FALSE,
            whatsapp_status=CASE
                WHEN whatsapp_status IN ('ENVIADO','ENTREGUE','LIDO') THEN whatsapp_status
                ELSE 'ENCERRADO'
            END,
            whatsapp_proxima_tentativa=NULL,
            concluido_em=COALESCE(concluido_em,%s,NOW()),
            atualizado_em=NOW()
        WHERE id=%s AND barbearia_id=%s
        RETURNING *""",
        (method, pending, amount, pending, paid_at, None if pending else amount, visit_at, appointment_id, shop_id),
    )
    completed = cur.fetchone()
    if previous_method is None:
        _write_payment_history(cur, appointment, "pendente" if pending else "registrado",
                               None, method, actor, previous_price, amount, client_id=client_id)

    # fidelidade_cliente é um cadastro compartilhado: preserve o contato
    # enquanto houver outro agendamento ativo do mesmo cliente.
    if phone and not has_active:
        cur.execute(
            """UPDATE fidelidade_cliente SET cliente_telefone=NULL
            WHERE barbearia_id=%s AND cliente_telefone=%s""",
            (shop_id, phone),
        )

    return completed


def update_appointment_payment(appointment_id: int, shop_id: int, method: str,
                               *, actor: dict, barber_id: int | None = None,
                               reason: str | None = None, final_price: Decimal | None = None) -> dict:
    with db() as cur:
        appointment = _locked_appointment(cur, appointment_id, shop_id, barber_id)
        if appointment["status"] not in COMPLETED_STATUSES:
            raise InvalidAppointmentStatusError
        previous_method = appointment["forma_pagamento"]
        previous_price, amount = _payment_values(appointment, final_price)
        if previous_method == method and previous_price == amount:
            return appointment
        if previous_method and not (reason or "").strip():
            raise PaymentCorrectionReasonError

        # A correção preserva a data de recebimento e o preço antes do primeiro ajuste.
        preserve_price = "preco_original=COALESCE(preco_original,preco)," if "preco_original" in appointment else ""
        cur.execute(
            f"""UPDATE agendamentos SET forma_pagamento=%s,pagamento_pendente=FALSE,
                {preserve_price}
                preco=%s,
                pago_em=CASE WHEN forma_pagamento IS NULL THEN NOW()
                             ELSE COALESCE(pago_em,concluido_em) END,
                valor_recebido=%s,
                atualizado_em=NOW()
            WHERE id=%s AND barbearia_id=%s RETURNING *""",
            (method, amount, amount, appointment_id, shop_id),
        )
        updated = cur.fetchone()
        if previous_price != amount:
            # O histórico privado só possui o identificador interno, nunca o telefone.
            # Não tente adivinhar o cadastro pelo nome em lançamentos anteriores à 023.
            cur.execute(
                """UPDATE clientes SET total_gasto=total_gasto+%s, atualizado_em=NOW()
                WHERE barbearia_id=%s AND id=(
                    SELECT cliente_id FROM agendamento_pagamento_historico
                    WHERE barbearia_id=%s AND agendamento_id=%s AND cliente_id IS NOT NULL
                    ORDER BY id LIMIT 1
                )""",
                (amount - previous_price, shop_id, shop_id, appointment_id),
            )
        _write_payment_history(cur, appointment, "corrigido" if previous_method else "registrado",
                               previous_method, method, actor, previous_price, amount, reason)
        return updated
