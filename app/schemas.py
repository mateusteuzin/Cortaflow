from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, NaiveDatetime, field_validator


def normalize_email(value: EmailStr | None):
    if value is None:
        return value
    return str(value).strip().lower()


def normalize_brazilian_phone(value: str | None) -> str:
    digits = "".join(character for character in str(value or "") if character.isdigit())
    if not digits:
        return ""
    if digits.startswith("55") and len(digits) in {12, 13}:
        digits = digits[2:]
    if len(digits) not in {10, 11} or digits[:2] in {"00", "01", "10"}:
        raise ValueError("Informe um telefone brasileiro válido com DDD")
    if len(digits) == 11 and digits[2] != "9":
        raise ValueError("Celular brasileiro deve começar com 9 após o DDD")
    return digits


def validate_password(value: str) -> str:
    if len(value.encode("utf-8")) > 72:
        raise ValueError("A senha não pode ultrapassar 72 bytes")
    if value.lower() in {
        "12345678",
        "password",
        "senha123",
        "qwerty123",
        "admin123",
    }:
        raise ValueError("Escolha uma senha menos comum")
    if value.isspace():
        raise ValueError("A senha não pode conter apenas espaços")
    return value


class Register(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    nome: str = Field(min_length=2, max_length=120)
    email: EmailStr
    senha: str = Field(min_length=12, max_length=72)
    telefone: str = Field(default="", max_length=30)
    barbearia_nome: str = Field(min_length=2, max_length=160)
    plano: Literal["essencial", "profissional", "premium"] = "profissional"

    @field_validator("email")
    @classmethod
    def normalize_registration_email(cls, value):
        return normalize_email(value)

    @field_validator("senha")
    @classmethod
    def validate_registration_password(cls, value):
        return validate_password(value)


class Login(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr
    senha: str = Field(min_length=1, max_length=72)

    @field_validator("email")
    @classmethod
    def normalize_login_email(cls, value):
        return normalize_email(value)


class ResendVerification(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_resend_email(cls, value):
        return normalize_email(value)


class VerificationSession(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=20, max_length=200)


class ForgotPassword(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_recovery_email(cls, value):
        return normalize_email(value)


class ResetPassword(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=20, max_length=200)
    senha: str = Field(min_length=12, max_length=72)

    @field_validator("senha")
    @classmethod
    def validate_new_password(cls, value):
        return validate_password(value)


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan: Literal["essencial", "profissional", "premium"]
    reactivate: bool = Field(default=False, strict=True)


class CheckoutSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=8, max_length=255, pattern=r"^cs_(test_)?[A-Za-z0-9_]+$")


class Barber(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    nome: str = Field(min_length=2, max_length=120)
    cargo: str = Field(default="Barbeiro", max_length=80)
    notification_email: EmailStr | None = None
    telefone: str = Field(default="", max_length=30)
    whatsapp: str = Field(default="", max_length=30)
    comissao_percentual: Decimal = Field(default=40, ge=0, le=100)
    foto_url: str = ""
    ativo: bool = True
    enviar_convite: bool = False

    @field_validator("notification_email")
    @classmethod
    def normalize_barber_email(cls, value):
        return normalize_email(value)

    @field_validator("telefone", "whatsapp")
    @classmethod
    def validate_barber_phone(cls, value):
        return normalize_brazilian_phone(value)


class BarberSelfUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    nome: str = Field(min_length=2, max_length=120)
    cargo: str = Field(default="Barbeiro", max_length=80)
    notification_email: EmailStr | None = None
    telefone: str = Field(default="", max_length=30)
    whatsapp: str = Field(default="", max_length=30)
    foto_url: str = ""

    @field_validator("notification_email")
    @classmethod
    def normalize_self_email(cls, value):
        return normalize_email(value)

    @field_validator("telefone", "whatsapp")
    @classmethod
    def validate_self_phone(cls, value):
        return normalize_brazilian_phone(value)


class CustomerCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    nome: str = Field(min_length=2, max_length=160)
    telefone: str = Field(pattern=r"^[0-9]{10,11}$")
    email: EmailStr | None = None


class Appointment(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    barbeiro_id: int
    servico_id: int | None = None
    cliente_nome: str
    cliente_telefone: str
    cliente_email: EmailStr | None = None
    data_hora: datetime
    duracao_minutos: int = Field(default=30, ge=15, le=240)
    servico: str = "Corte"
    preco: Decimal = Field(default=45, ge=0)
    observacoes: str = Field(default="", max_length=500)
    whatsapp_autorizado: bool = False


PaymentMethod = Literal["pix", "dinheiro", "cartao"]
CompletionPaymentMethod = Literal["pix", "dinheiro", "cartao", "pendente"]
FinalPrice = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2, allow_inf_nan=False)]


class CompletedAppointment(Appointment):
    servico_id: int
    cliente_nome: str = Field(min_length=2, max_length=120)
    cliente_telefone: str = ""
    data_hora: NaiveDatetime
    forma_pagamento: CompletionPaymentMethod
    valor_final: FinalPrice | None = None
    recebido_hoje: bool = False
    whatsapp_autorizado: Literal[False] = False

    @field_validator("cliente_telefone")
    @classmethod
    def normalize_phone(cls, value):
        digits = "".join(character for character in value if character in "0123456789")
        if len(digits) in (12, 13) and digits.startswith("55"):
            digits = digits[2:]
        if value and len(digits) not in (10, 11):
            raise ValueError("Informe um telefone com DDD e 10 ou 11 dígitos")
        return digits


class AppointmentCompletion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forma_pagamento: CompletionPaymentMethod
    valor_final: FinalPrice | None = None


class AppointmentPaymentUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    forma_pagamento: PaymentMethod
    valor_final: FinalPrice | None = None
    motivo: str | None = Field(default=None, max_length=240)


class AppointmentUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    barbeiro_id: int | None = None
    servico_id: int | None = None
    cliente_nome: str | None = None
    cliente_telefone: str | None = None
    cliente_email: EmailStr | None = None
    data_hora: datetime | None = None
    status: str | None = None
    forma_pagamento: CompletionPaymentMethod | None = None
    valor_final: FinalPrice | None = None
    servico: str | None = None
    preco: Decimal | None = None
    observacoes: str | None = Field(default=None, max_length=500)


class PushSubscriptionKeys(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    p256dh: str = Field(min_length=20, max_length=512)
    auth: str = Field(min_length=8, max_length=256)


class PushSubscription(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", populate_by_name=True)

    endpoint: str = Field(min_length=20, max_length=2048)
    expiration_time: int | None = Field(default=None, alias="expirationTime")
    keys: PushSubscriptionKeys

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value):
        from .services.push_endpoints import validate_push_endpoint
        return validate_push_endpoint(value)


class PublicAppointment(Appointment):
    model_config = ConfigDict(extra="forbid")
    cliente_email: EmailStr


class Product(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    nome: str
    preco: Decimal = Field(ge=0)
    custo_unitario: Decimal = Field(default=0, ge=0)
    quantidade_estoque: int = Field(default=0, ge=0)


class Expense(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    descricao: str = Field(min_length=2, max_length=160)
    categoria: Literal["aluguel", "agua", "energia", "internet", "materiais", "marketing", "manutencao", "impostos", "outros"]
    valor: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    data: date
    recorrente: bool = False
    observacao: str = Field(default="", max_length=500)


class Service(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    nome: str = Field(min_length=2, max_length=120)
    descricao: str = Field(default="", max_length=240)
    duracao_minutos: int = Field(default=30, ge=10, le=480)
    preco: Decimal = Field(ge=0)
    imagem_url: str = ""


class ProductSale(BaseModel):
    model_config = ConfigDict(extra="forbid")

    produto_id: int
    quantidade: int = Field(default=1, gt=0)


class Cut(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    cliente_telefone: str
    cliente_nome: str = ""


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agendamento_id: int


class BookingAppearance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    booking_theme: str = Field(pattern=r"^(fluxo|jade|noite|ambar|iris|rosa|terra|lima|#[0-9a-fA-F]{6})$")
    booking_mode: Literal["light", "dark", "auto"]

    @field_validator("booking_theme")
    @classmethod
    def valid_theme(cls, value: str):
        return value.lower()


class ShopUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    nome: str
    telefone: str = ""
    endereco: str = ""
    cnpj: str = ""
    logo_url: str = ""
    email_notificacoes: EmailStr | None = None
    notificar_novos_agendamentos: bool = True
    public_booking_enabled: bool = True

    @field_validator("email_notificacoes")
    @classmethod
    def normalize_notification_email(cls, value):
        return normalize_email(value)


class LunchSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    barbeiro_ids: set[int] = Field(min_length=1)
    dias: set[int] = Field(min_length=1, max_length=7)
    inicio: time | None = None
    fim: time | None = None

    @field_validator("dias")
    @classmethod
    def valid_days(cls, days):
        if not days <= set(range(7)):
            raise ValueError("Escolha dias da semana válidos")
        return days

    @field_validator("inicio", "fim")
    @classmethod
    def local_minutes(cls, value):
        if value and (value.tzinfo or value.second or value.microsecond):
            raise ValueError("Use o horário local em horas e minutos")
        return value


class BusinessHour(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dia_semana: int = Field(ge=0, le=6)
    ativo: bool = True
    hora_inicio: time | None = None
    hora_fim: time | None = None
