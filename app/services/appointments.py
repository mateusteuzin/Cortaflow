from ..database import db


class AppointmentNotFoundError(Exception):
    pass


class InvalidAppointmentStatusError(Exception):
    pass


class PaymentCorrectionReasonError(Exception):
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


def _write_payment_history(cur, appointment, action, previous, method, actor, reason=None):
    cur.execute(
        """INSERT INTO agendamento_pagamento_historico(
            agendamento_id,barbearia_id,acao,forma_anterior,forma_nova,usuario_id,usuario_nome,motivo
        ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (appointment["id"], appointment["barbearia_id"], action, previous, method,
         actor["id"], actor["nome"], reason),
    )


def complete_appointment(appointment_id: int, shop_id: int, payment_method: str,
                         *, actor: dict, barber_id: int | None = None) -> dict:
    """Conclui e anonimiza um agendamento da barbearia em uma transação."""
    with db() as cur:
        appointment = _locked_appointment(cur, appointment_id, shop_id, barber_id)
        return complete_saved_appointment(cur, appointment, payment_method, actor=actor)


def complete_saved_appointment(cur, appointment: dict, payment_method: str, *, actor: dict) -> dict:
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
    pending = payment_method == "pendente" and previous_method is None
    method = previous_method or (None if pending else payment_method)

    # O cadastro do cliente e a fidelidade precisam do telefone antes da anonimização.
    if phone:
        cur.execute(
            """UPDATE clientes SET total_visitas=total_visitas+1,
                total_gasto=total_gasto+%s,ultima_visita=NOW(),
                ultimo_servico=%s,nome=%s,atualizado_em=NOW()
            WHERE barbearia_id=%s AND telefone=%s""",
            (appointment.get("preco") or 0, appointment.get("servico"),
             appointment["cliente_nome"], shop_id, phone),
        )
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

    cur.execute(
        """UPDATE agendamentos SET
            status='concluido',
            forma_pagamento=%s,
            pagamento_pendente=%s,
            pago_em=CASE WHEN NOT %s THEN COALESCE(pago_em,concluido_em,NOW()) END,
            valor_recebido=CASE WHEN NOT %s THEN COALESCE(valor_recebido,preco) END,
            cliente_email=NULL,
            cliente_telefone=NULL,
            whatsapp_telefone=NULL,
            whatsapp_autorizado=FALSE,
            whatsapp_status=CASE
                WHEN whatsapp_status IN ('ENVIADO','ENTREGUE','LIDO') THEN whatsapp_status
                ELSE 'ENCERRADO'
            END,
            whatsapp_proxima_tentativa=NULL,
            concluido_em=COALESCE(concluido_em,NOW()),
            atualizado_em=NOW()
        WHERE id=%s AND barbearia_id=%s
        RETURNING *""",
        (method, pending, pending, pending, appointment_id, shop_id),
    )
    completed = cur.fetchone()
    if previous_method is None:
        _write_payment_history(cur, appointment, "pendente" if pending else "registrado",
                               None, method, actor)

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
                               reason: str | None = None) -> dict:
    with db() as cur:
        appointment = _locked_appointment(cur, appointment_id, shop_id, barber_id)
        if appointment["status"] not in COMPLETED_STATUSES:
            raise InvalidAppointmentStatusError
        previous_method = appointment["forma_pagamento"]
        if previous_method == method:
            return appointment
        if previous_method and not reason:
            raise PaymentCorrectionReasonError

        # Corrigir a forma não altera a data em que o dinheiro entrou no caixa.
        cur.execute(
            """UPDATE agendamentos SET forma_pagamento=%s,pagamento_pendente=FALSE,
                pago_em=CASE WHEN forma_pagamento IS NULL THEN NOW()
                             ELSE COALESCE(pago_em,concluido_em) END,
                valor_recebido=COALESCE(valor_recebido,preco),
                atualizado_em=NOW()
            WHERE id=%s AND barbearia_id=%s RETURNING *""",
            (method, appointment_id, shop_id),
        )
        updated = cur.fetchone()
        _write_payment_history(cur, appointment, "corrigido" if previous_method else "registrado",
                               previous_method, method, actor, reason)
        return updated
