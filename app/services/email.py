import json
import hashlib
import logging
import os
from datetime import datetime
from html import escape
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from uuid import uuid4

from ..database import one
from .whatsapp import normalize_phone

logger = logging.getLogger(__name__)
BRAND_ICON_URL = "https://cortaflow.com.br/icons/icon-192.png"
RESEND_ENDPOINT = "https://api.resend.com/emails"
DEFAULT_SENDER = "onboarding@resend.dev"
DEFAULT_BASE_URL = "https://cortaflow.com.br"
TRANSACTIONAL_HEADERS = {
    "Auto-Submitted": "auto-generated",
    "X-Auto-Response-Suppress": "All",
}


def _public_url(path: str) -> str:
    base_url = os.getenv("PUBLIC_BASE_URL", DEFAULT_BASE_URL).strip().rstrip("/")
    return f"{base_url}{path}"


def _email_frame(title: str, preview: str, header: str, content: str, footer: str) -> str:
    """Wrap trusted template fragments. Plain title and preview are escaped here."""
    return f"""<!doctype html>
<html lang="pt-BR"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{escape(title)}</title>
<style>
  table,td {{ mso-table-lspace:0pt;mso-table-rspace:0pt; }}
  body,table,td,a {{ -webkit-text-size-adjust:100%; }}
  td {{ overflow-wrap:anywhere; }}
  img {{ border:0;display:block; }}
  @media only screen and (max-width: 640px) {{
    .wrap {{ padding:10px 6px!important; }}
    .inset {{ padding:22px 18px!important; }}
    .headline {{ font-size:24px!important; }}
    .detail {{ width:94px!important; }}
    .cta {{ padding:16px 8px!important; }}
  }}
</style></head>
<body style="margin:0;background:#eff3fb;font:15px/1.55 Arial,Helvetica,sans-serif;color:#102046">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all">{escape(preview)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eff3fb">
<tr><td class="wrap" align="center" style="padding:30px 10px">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="table-layout:fixed;width:100%;max-width:600px;background:#ffffff;border-radius:18px;overflow:hidden;border:1px solid #dbe4f4;text-align:left">
  <tr><td class="inset" style="padding:24px 32px;background:#1539db;color:#fff;border-bottom:4px solid #b9fbe5">{header}</td></tr>
  <tr><td class="inset" style="padding:28px 32px">{content}</td></tr>
  <tr><td class="inset" style="padding:20px 32px;background:#f7f9fe;border-top:1px solid #e2e9f6;font-size:13px;line-height:1.6;color:#506180">{footer}</td></tr>
</table></td></tr></table></body></html>"""


def _email_action(url: str, label: str) -> str:
    return f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:22px">
      <tr><td align="center" style="background:#1539db;border-radius:11px;mso-padding-alt:16px">
      <a class="cta" href="{escape(url, quote=True)}" style="display:block;padding:16px 12px;color:#ffffff;font-size:16px;font-weight:bold;text-decoration:none;line-height:1.35">{escape(label)} &nbsp;→</a>
      </td></tr></table>"""


def _transactional_html(
    *,
    preheader: str,
    eyebrow: str,
    title: str,
    owner_name: str,
    intro: str,
    action_label: str,
    action_url: str,
    callout_title: str,
    callout_text: str,
    expiry_text: str | None,
    closing_text: str,
    footer_text: str,
    details_html: str = "",
) -> str:
    safe_url = escape(action_url, quote=True)
    safe_name = escape(owner_name.strip() or "cliente CortaFlow")
    expiry = f'<p style="margin:12px 0 0;color:#506180;font-size:13px">{escape(expiry_text)}</p>' if expiry_text else ""
    header = f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0">
      <tr><td width="46"><img src="{BRAND_ICON_URL}" width="38" height="38" alt=""></td>
      <td style="color:#fff;font-size:24px;letter-spacing:-1px"><strong>CortaFlow</strong></td></tr></table>"""
    content = f"""
      <strong style="font-size:12px;color:#1539db;text-transform:uppercase;letter-spacing:1px">{escape(eyebrow)}</strong>
      <h1 class="headline" style="font-size:30px;line-height:1.16;letter-spacing:-1px;margin:8px 0 20px">{escape(title)}</h1>
      <p style="margin:0 0 8px">Olá, <strong>{safe_name}</strong>.</p>
      <p style="margin:0;color:#435574">{escape(intro)}</p>
      {details_html}
      {_email_action(action_url, action_label)}
      {expiry}
      <div style="background:#ecfbf6;color:#13483f;border-left:3px solid #46dcb1;padding:15px 18px;margin-top:22px;font-size:14px">
        <strong>{escape(callout_title)}</strong><br>{escape(callout_text)}
      </div>"""
    footer = f"""{escape(closing_text)}<br>{escape(footer_text)}
      <p style="margin:12px 0 4px">Se o botão não abrir, copie o link para o navegador.</p>
      <a href="{safe_url}" style="color:#2646b2;word-break:break-all;font-size:12px">{safe_url}</a>"""
    return _email_frame(title, preheader, header, content, footer)


def _send_transactional_email(
    *,
    email: str,
    subject: str,
    html: str,
    text: str,
    log_label: str,
    idempotency_key: str | None = None,
) -> bool:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("EMAIL_FROM", DEFAULT_SENDER).strip()
    if not api_key:
        logger.warning("RESEND_API_KEY não configurada; %s não enviado", log_label)
        return False
    payload = json.dumps({
        "from": sender,
        "to": [email],
        "subject": subject.replace("\r", " ").replace("\n", " ").strip(),
        "html": html,
        "text": text,
        "headers": {
            **TRANSACTIONAL_HEADERS,
            "X-Entity-Ref-ID": "cortaflow-" + (
                hashlib.sha256(idempotency_key.encode()).hexdigest()[:32] if idempotency_key else uuid4().hex
            ),
        },
    }).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "CortaFlow/1.0",
    }
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key[:256]
    request = Request(RESEND_ENDPOINT, data=payload, method="POST", headers=headers)
    try:
        with urlopen(request, timeout=15) as response:
            response.read()
        return True
    except (HTTPError, URLError, TimeoutError, ValueError) as error:
        logger.warning("Falha ao enviar %s para %s: %s", log_label, email, error)
        return False


def send_account_verification(email: str, owner_name: str, verification_token: str) -> bool:
    """Envia a confirmação de propriedade do e-mail do dono da barbearia."""
    verification_url = _public_url(
        f"/api/auth/verificar-email?token={quote(verification_token, safe='')}"
    )
    intro = "Confirme seu endereço de e-mail para concluir o cadastro da sua barbearia."
    next_step = "Depois de confirmar, siga as instruções na tela para ativar seu plano. A confirmação do e-mail não gera cobrança."
    html = _transactional_html(
        preheader="Falta confirmar seu e-mail para continuar o cadastro no CortaFlow.",
        eyebrow="Confirmação de conta",
        title="Confirme seu e-mail",
        owner_name=owner_name,
        intro=intro,
        action_label="Confirmar meu e-mail",
        action_url=verification_url,
        callout_title="Próximo passo",
        callout_text=next_step,
        expiry_text="Por segurança, este link expira em 24 horas e só pode ser usado uma vez.",
        closing_text="Se você não iniciou este cadastro, ignore esta mensagem.",
        footer_text="Mensagem automática sobre o seu cadastro na CortaFlow.",
    )
    text = (
        "CORTAFLOW\n\n"
        "Confirme seu e-mail\n\n"
        f"Olá, {owner_name.strip() or 'cliente CortaFlow'}.\n\n"
        f"{intro}\n\n"
        f"Confirmar meu e-mail: {verification_url}\n\n"
        f"{next_step}\n\n"
        "Por segurança, este link expira em 24 horas e só pode ser usado uma vez.\n\n"
        "Se você não iniciou este cadastro, ignore esta mensagem."
    )
    return _send_transactional_email(
        email=email,
        subject="Confirme seu e-mail | CortaFlow",
        html=html,
        text=text,
        log_label="confirmação de conta",
    )


def send_password_reset(email: str, owner_name: str, reset_token: str) -> bool:
    """Envia um link de uso único para redefinir a senha."""
    reset_url = _public_url(
        f"/api/auth/redefinir-senha?token={quote(reset_token, safe='')}"
    )
    html = _transactional_html(
        preheader="Use o link seguro para definir uma nova senha na CortaFlow.",
        eyebrow="Segurança da conta",
        title="Defina uma nova senha",
        owner_name=owner_name,
        intro=(
            "Recebemos uma solicitação para redefinir a senha da sua conta. "
            "Use o botão abaixo para escolher uma nova senha."
        ),
        action_label="Definir nova senha",
        action_url=reset_url,
        callout_title="Link protegido",
        callout_text=(
            "Este link é pessoal, de uso único e não deve ser compartilhado com ninguém."
        ),
        expiry_text="O link expira em 24 horas. Depois disso, solicite uma nova redefinição.",
        closing_text=(
            "Não solicitou essa alteração? Ignore esta mensagem. Sua senha atual "
            "continuará funcionando normalmente."
        ),
        footer_text="Mensagem automática de segurança da sua conta CortaFlow.",
    )
    text = (
        "CORTAFLOW\n\n"
        "Defina uma nova senha\n\n"
        f"Olá, {owner_name.strip() or 'cliente CortaFlow'}.\n\n"
        "Recebemos uma solicitação para redefinir a senha da sua conta.\n\n"
        f"Definir nova senha: {reset_url}\n\n"
        "Este link é pessoal, de uso único e expira em 24 horas. Não compartilhe "
        "este endereço com ninguém.\n\n"
        "Não solicitou essa alteração? Ignore esta mensagem. Sua senha atual "
        "continuará funcionando normalmente."
    )
    return _send_transactional_email(
        email=email,
        subject="Redefinição de senha | CortaFlow",
        html=html,
        text=text,
        log_label="recuperação de senha",
    )


def send_barber_invitation(
    email: str,
    barber_name: str,
    reset_token: str,
    shop_name: str,
    barber_id: int,
) -> bool:
    access_url = _public_url(
        f"/api/auth/redefinir-senha?token={quote(reset_token, safe='')}"
    )
    html = _transactional_html(
        preheader=f"Você recebeu acesso à equipe da {shop_name} no CortaFlow.",
        eyebrow="Convite para a equipe",
        title="Crie sua senha de acesso",
        owner_name=barber_name,
        intro=(
            f"A administração da {shop_name} vinculou você à equipe. "
            "Crie sua senha para atualizar seus próprios dados de contato."
        ),
        action_label="Criar minha senha",
        action_url=access_url,
        callout_title="Acesso individual",
        callout_text=(
            "Sua conta permite acessar somente seu resumo, sua agenda, seus insights e seus dados profissionais. "
            "Financeiro geral e configurações administrativas continuam protegidos."
        ),
        expiry_text="Por segurança, este convite expira em 30 minutos.",
        closing_text="Se você não reconhece este convite, ignore esta mensagem.",
        footer_text="Mensagem automática de acesso à equipe CortaFlow.",
    )
    text = (
        "CORTAFLOW\n\n"
        "Crie sua senha de acesso\n\n"
        f"Olá, {barber_name}.\n\n"
        f"A administração da {shop_name} vinculou você à equipe.\n\n"
        f"Criar minha senha: {access_url}\n\n"
        "O convite expira em 30 minutos e libera somente seu resumo, sua agenda, seus insights e seu perfil."
    )
    return _send_transactional_email(
        email=email,
        subject=f"Convite para a equipe | {shop_name}",
        html=html,
        text=text,
        log_label="convite de profissional",
        idempotency_key=(
            f"barber-invite/{barber_id}/"
            f"{hashlib.sha256(reset_token.encode('utf-8')).hexdigest()[:16]}"
        ),
    )


def send_trial_reminder(email: str, owner_name: str, shop_name: str, trial_end: datetime,
                        days: int, subscription_id: str) -> bool:
    """The link carries no payment credentials. The owner signs in before opening Stripe."""
    when = {3: "em 3 dias", 1: "amanhã"}[days]
    title = f"Seu teste grátis termina {when}"
    deadline = trial_end.strftime("%d/%m/%Y às %H:%M")
    url = _public_url("/painel?acao=cadastrar-cartao")
    intro = (f"O teste grátis de {shop_name} termina em {deadline} (horário de Brasília). "
             "Cadastre um cartão para continuar usando a agenda e o painel sem interrupção.")
    terms = ("Com o cartão cadastrado, a mensalidade do seu plano começa no fim do teste. "
             "Sem uma forma de pagamento, o acesso será encerrado nessa data.")
    security = "Entre na conta do titular e informe os dados do cartão somente na Stripe."
    html = _transactional_html(
        preheader=f"{shop_name} · {deadline}", eyebrow="Sua assinatura", title=title,
        owner_name=owner_name, intro=intro, action_label="Cadastrar cartão", action_url=url,
        callout_title="O que acontece no fim do teste?", callout_text=terms,
        expiry_text=None, closing_text=security,
        footer_text="Se você já cadastrou um cartão, pode ignorar este lembrete.",
    )
    text = (f"Olá, {owner_name}.\n\n{title}.\n{intro}\n\nCadastrar cartão: {url}\n\n"
            f"{terms}\n\n{security}\nSe você já cadastrou um cartão, pode ignorar este lembrete.")
    key = hashlib.sha256(f"{subscription_id}:{int(trial_end.timestamp())}:{days}".encode()).hexdigest()
    return _send_transactional_email(
        email=email, subject=f"CortaFlow | {title}", html=html, text=text,
        log_label="lembrete de fim do teste", idempotency_key=f"trial-ending-{key}",
    )


def send_subscription_confirmation(
    email: str,
    owner_name: str,
    plan_name: str,
    amount_cents: int,
    period_end: datetime | None,
    *,
    trial: bool = False,
    paid: bool = True,
) -> bool:
    """Diferencia a ativação do teste, a assinatura sem cobrança e o pagamento."""
    label = "Teste grátis ativado" if trial else "Pagamento confirmado" if paid else "Assinatura ativada"
    title = "Seu teste grátis começou" if trial else "Sua assinatura está ativa"
    intro = ("Seu painel já está disponível. Cadastre os serviços, defina os horários e compartilhe o link da sua agenda."
             if trial else "Recebemos seu pagamento. Seu painel já está disponível."
             if paid else "Seu acesso ao painel está liberado.")
    date_label = "Fim do teste" if trial else "Próxima renovação"
    price_label = "Mensalidade após o teste" if trial else "Valor mensal"
    status = "Em teste" if trial else "Ativa"
    amount = f"{amount_cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    renewal = period_end.strftime("%d/%m/%Y") if period_end else "consulte no painel"
    panel_url = _public_url("/painel")
    details_html = f"""
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:24px 0 0;background:#f3f6ff;border:1px solid #dbe4f4;">
                <tr>
                  <td style="padding:18px 20px;color:#435574;font-size:14px;line-height:1.8;">
                    <strong style="display:block;color:#102046;font-size:17px;">{escape(plan_name)}</strong>
                    <span>{price_label}: <strong>R$ {amount}</strong></span><br>
                    <span>{date_label}: <strong>{renewal}</strong></span><br>
                    <span>Status: <strong style="color:#00674d;">{status}</strong></span>
                  </td>
                </tr>
              </table>"""
    html = _transactional_html(
        preheader=f"{label} · {plan_name} · {date_label} em {renewal}",
        eyebrow=label,
        title=title,
        owner_name=owner_name,
        intro=intro,
        action_label="Acessar meu painel",
        action_url=panel_url,
        callout_title="Cobrança protegida pela Stripe",
        callout_text=(
            "Os dados do seu cartão são processados com segurança pela Stripe e "
            "não ficam armazenados na CortaFlow."
        ),
        expiry_text=None,
        closing_text=(
            "Você pode consultar os detalhes ou gerenciar sua assinatura na área "
            "Minha assinatura do painel."
        ),
        footer_text="Mensagem automática sobre a sua assinatura CortaFlow.",
        details_html=details_html,
    )
    text = (
        "CORTAFLOW\n\n"
        f"{title}\n\n"
        f"Olá, {owner_name.strip() or 'cliente CortaFlow'}.\n\n"
        f"{intro}\n\n"
        f"Plano: {plan_name}\n"
        f"{price_label}: R$ {amount}\n"
        f"{date_label}: {renewal}\n"
        f"Status: {status}\n\n"
        f"Acessar meu painel: {panel_url}\n\n"
        "Os dados do seu cartão são processados com segurança pela Stripe e não "
        "ficam armazenados na CortaFlow."
    )
    return _send_transactional_email(
        email=email,
        subject=f"{label} | {plan_name}",
        html=html,
        text=text,
        log_label="confirmação da assinatura",
    )


def _brand_header(label: str, title: str, logo_url: str | None = None) -> str:
    candidate = (logo_url or "").strip()
    parsed = urlparse(candidate)
    has_remote_logo = parsed.scheme == "https" and bool(parsed.netloc)
    has_local_logo = candidate.startswith("/assets/")
    image_url = candidate if has_remote_logo else _public_url(candidate) if has_local_logo else BRAND_ICON_URL
    image_alt = f"Logo da {title}" if has_remote_logo or has_local_logo else "CortaFlow"
    return f"""
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
        <tr><td width="68"><img src="{escape(image_url, quote=True)}" width="52" height="52" alt="{escape(image_alt, quote=True)}" style="display:block;width:52px;height:52px;border-radius:50%;border:1px solid #7291ff;object-fit:contain"></td>
        <td><div style="color:#b9fbe5;font-weight:bold;font-size:12px;letter-spacing:1px;text-transform:uppercase">{escape(label)}</div>
        <h1 style="color:#ffffff;font-size:23px;line-height:1.2;margin:4px 0 0;letter-spacing:-.6px">{escape(title)}</h1></td></tr>
      </table>"""


def _format_date(value: datetime) -> tuple[str, str]:
    weekdays = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
    months = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
    return f"{weekdays[value.weekday()]}, {value.day} de {months[value.month - 1]}", value.strftime("%H:%M")


def _owner_whatsapp_url(item: dict) -> str | None:
    try:
        phone = normalize_phone(item.get("cliente_telefone") or "")
    except ValueError:
        return None
    message = (
        f"Olá, {item.get('cliente_nome') or 'cliente'}! "
        f"Aqui é da {item.get('barbearia_nome') or 'barbearia'}. "
        f"Recebemos seu agendamento de {item.get('servico') or 'serviço'}."
    )
    return f"https://wa.me/{phone}?text={quote(message)}"


def _booking_message(item: dict, label: str, heading: str, *, client: bool = False, owner: bool = False) -> str:
    day, hour = _format_date(item["data_hora"])
    shop = str(item["barbearia_nome"])
    customer = str(item["cliente_nome"])
    amount = f"{float(item['preco']):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    reference = f"#{int(item['id']):04d}"
    rows = [("Serviço", item["servico"]), ("Profissional", item["barbeiro_nome"]), ("Valor", f"R$ {amount}")]
    action = ""
    contact = ""
    if client:
        phone = str(item.get("barbearia_telefone") or "").strip()
        try:
            number = normalize_phone(phone)
        except ValueError:
            number = ""
        if number:
            message = quote(f"Olá! Tenho uma reserva {reference} na {shop}.")
            link = f"https://wa.me/{number}?text={message}"
            action = _email_action(link, "Falar com a barbearia")
            contact = f'<p style="margin:12px 0 0;text-align:center;color:#506180;font-size:13px">WhatsApp &nbsp; <a style="color:#1539db" href="{link}">{escape(phone)}</a></p>'
        else:
            contact = '<p style="margin:18px 0 0">Para mudar o horário, entre em contato com a barbearia.</p>'
        intro = f"Olá, <strong>{escape(customer)}</strong>. Seu horário está reservado."
        footer = f"Mensagem automática da {escape(shop)}. Agendamento realizado pelo CortaFlow."
    else:
        intro = f"Cliente &nbsp; <strong>{escape(customer)}</strong>"
        phone = escape(str(item.get("cliente_telefone") or "Não informado"))
        address = item.get("cliente_email") or ""
        email_link = (f'<a style="color:#1539db" href="mailto:{quote(address, safe="@.+-")}">{escape(address)}</a>'
                      if address else "Não informado")
        phone_label = "WhatsApp" if owner else "Telefone"
        contact = f'<p style="margin:16px 0 0;color:#435574;font-size:14px">{phone_label}: {phone}<br>E-mail: {email_link}</p>'
        if owner:
            link = _owner_whatsapp_url(item)
            if link:
                action = _email_action(link, "Abrir conversa no WhatsApp")
            footer = "Você ativou os avisos de novos agendamentos no CortaFlow."
        else:
            if item.get("observacoes"):
                rows.append(("Observações", item["observacoes"]))
            action = _email_action(_public_url(f"/painel?view=agenda&appointment={int(item['id'])}"), "Abrir no painel")
            footer = "Aviso do CortaFlow para o profissional responsável ou, na falta de um e-mail cadastrado, para a administração."
    details = "".join(
        f'<tr><td class="detail" width="126" style="padding:12px 4px 12px 0;border-bottom:1px solid #dfe6f3;color:#506180;font-size:14px">{key}</td>'
        f'<td align="right" style="padding:12px 0;border-bottom:1px solid #dfe6f3;font-weight:bold">{escape(str(value))}</td></tr>'
        for key, value in rows
    )
    content = f"""
      <h2 class="headline" style="margin:0 0 8px;font-size:27px;line-height:1.2;letter-spacing:-.9px">{escape(heading)}</h2>
      <p style="margin:0 0 20px;color:#435574">{intro}</p>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eaf0ff;border-radius:12px">
      <tr><td style="padding:16px 4px 16px 16px;color:#1539db;font-size:27px;line-height:1.2;letter-spacing:-1px;font-weight:bold" width="92">{hour}</td>
      <td style="padding:16px 14px 16px 0;font-size:15px;font-weight:bold;line-height:1.35">{escape(day.capitalize())}</td></tr>
      </table>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="table-layout:fixed;margin-top:8px">{details}</table>
      {action}{contact}"""
    header = _brand_header(f"{label} · {reference}", shop, item.get("barbearia_logo_url"))
    return _email_frame(f"{heading} | {shop}", f"{shop} · {label} · {day} às {hour}", header, content, footer)


def _email_html(item: dict) -> str:
    return _booking_message(item, "Reserva", "Reserva confirmada", client=True)


def _owner_email_html(item: dict) -> str:
    return _booking_message(item, "Agenda", "Novo agendamento", owner=True)


def _barber_notification_html(item: dict, event: str) -> str:
    label, heading = {
        "novo": ("NOVO AGENDAMENTO", "Novo horário na sua agenda"),
        "reagendado": ("AGENDAMENTO ALTERADO", "Um horário foi reagendado"),
        "cancelado": ("AGENDAMENTO CANCELADO", "Um horário foi cancelado"),
    }[event]
    return _booking_message(item, label, heading)


def send_barber_appointment_notification(
    appointment_id: int,
    event: str = "novo",
    event_key: str | None = None,
) -> bool:
    if event not in {"novo", "reagendado", "cancelado"}:
        raise ValueError("Evento de notificação inválido")
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("EMAIL_FROM", DEFAULT_SENDER).strip()
    item = one("""SELECT a.id,a.barbearia_id,a.barbeiro_id,a.cliente_nome,
        a.cliente_telefone,a.cliente_email,a.data_hora,a.servico,a.preco,
        a.observacoes,a.atualizado_em,b.nome barbeiro_nome,
        b.notification_email,s.nome barbearia_nome,s.logo_url barbearia_logo_url,
        s.email_notificacoes,s.notificar_novos_agendamentos
        FROM agendamentos a JOIN barbeiros b ON b.id=a.barbeiro_id
        JOIN barbearias s ON s.id=a.barbearia_id WHERE a.id=%s""", (appointment_id,))
    if not item or not item["notificar_novos_agendamentos"]:
        return False
    recipient = str(item.get("notification_email") or "").strip().lower()
    recipient_source = "barbeiro"
    if not recipient:
        recipient = str(item.get("email_notificacoes") or "").strip().lower()
        recipient_source = "administrativo"
        logger.warning(
            "Profissional %s sem e-mail de notificação; usando contingência administrativa",
            item["barbeiro_id"],
        )
    if not recipient:
        logger.warning(
            "Agendamento %s sem destinatário de notificação configurado",
            appointment_id,
        )
        return False
    if not api_key:
        logger.warning("RESEND_API_KEY não configurada; aviso do agendamento %s não enviado", appointment_id)
        return False
    key = event_key or str(item.get("atualizado_em") or item["id"])
    claimed = one("""INSERT INTO notificacoes_email(
        agendamento_id,barbearia_id,barbeiro_id,evento,event_key,destinatario,
        origem_destinatario,status)
        VALUES(%s,%s,%s,%s,%s,%s,%s,'processando')
        ON CONFLICT(agendamento_id,evento,event_key,destinatario) DO UPDATE
          SET status='processando',erro=NULL,atualizado_em=NOW()
          WHERE notificacoes_email.status='erro'
        RETURNING id""", (
            appointment_id,item["barbearia_id"],item["barbeiro_id"],event,
            key[:80],recipient,recipient_source,
        ))
    if not claimed:
        return False
    notification_id = claimed["id"]
    subjects = {
        "novo": f"Novo agendamento #{appointment_id:04d} - {item['barbearia_nome']}",
        "reagendado": f"Agendamento reagendado #{appointment_id:04d} - {item['barbearia_nome']}",
        "cancelado": f"Agendamento cancelado #{appointment_id:04d} - {item['barbearia_nome']}",
    }
    payload = json.dumps({
        "from": sender,
        "to": [recipient],
        "subject": subjects[event],
        "html": _barber_notification_html(item, event),
        "headers": TRANSACTIONAL_HEADERS,
    }).encode("utf-8")
    request = Request(RESEND_ENDPOINT, data=payload, method="POST", headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Idempotency-Key": f"appointment/{event}/{notification_id}",
        "User-Agent": "CortaFlow/1.0",
    })
    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read())
        one("""UPDATE notificacoes_email SET status='enviado',resend_message_id=%s,
            enviado_em=NOW(),erro=NULL,atualizado_em=NOW() WHERE id=%s RETURNING id""",
            (result.get("id"),notification_id))
        return True
    except (HTTPError, URLError, TimeoutError, ValueError) as error:
        detail = str(error)
        if isinstance(error, HTTPError):
            try:
                detail = error.read().decode("utf-8", errors="replace") or detail
            except OSError:
                pass
        one("""UPDATE notificacoes_email SET status='erro',erro=%s,
            atualizado_em=NOW() WHERE id=%s RETURNING id""",
            (detail[:500],notification_id))
        logger.warning(
            "Falha ao enviar evento %s do agendamento %s", event, appointment_id
        )
        return False


def send_appointment_confirmation(appointment_id: int) -> bool:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("EMAIL_FROM", "onboarding@resend.dev").strip()
    if not api_key:
        one("UPDATE agendamentos SET email_erro=%s WHERE id=%s RETURNING id", ("Resend não configurado", appointment_id))
        return False
    item = one("""SELECT a.id,a.cliente_nome,a.cliente_email,a.data_hora,a.servico,a.preco,
        b.nome barbeiro_nome,s.nome barbearia_nome,s.logo_url barbearia_logo_url,s.telefone barbearia_telefone FROM agendamentos a
        JOIN barbeiros b ON b.id=a.barbeiro_id JOIN barbearias s ON s.id=a.barbearia_id
        WHERE a.id=%s AND a.cliente_email IS NOT NULL AND NOT a.email_enviado
          AND a.status NOT IN ('concluido','realizado')""", (appointment_id,))
    if not item:
        return False
    payload = json.dumps({"from": sender, "to": [item["cliente_email"]],
        "subject": f"Reserva confirmada na {item['barbearia_nome']}", "html": _email_html(item)}).encode()
    request = Request("https://api.resend.com/emails", data=payload, method="POST", headers={
        "Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
        "Idempotency-Key": f"agendamento-confirmacao-{appointment_id}",
        "User-Agent": "CortaFlow/1.0"})
    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read())
        one("""UPDATE agendamentos SET email_enviado=true,email_enviado_em=NOW(),
            email_message_id=%s,email_erro=NULL WHERE id=%s RETURNING id""", (result.get("id"), appointment_id))
        return True
    except (HTTPError, URLError, TimeoutError, ValueError) as error:
        detail = str(error)
        if isinstance(error, HTTPError):
            try:
                detail = json.loads(error.read()).get("message", detail)
            except (ValueError, AttributeError):
                pass
        one("UPDATE agendamentos SET email_erro=%s WHERE id=%s RETURNING id", (detail[:500], appointment_id))
        logger.warning("Falha ao enviar confirmação do agendamento %s", appointment_id)
        return False


def send_owner_notification(appointment_id: int) -> bool:
    """Compatibilidade: agora direciona o aviso ao profissional responsável."""
    return send_barber_appointment_notification(
        appointment_id,
        event="novo",
        event_key=f"novo-{appointment_id}",
    )
