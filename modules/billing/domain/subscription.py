"""Assinatura de um tenant (EDI-139) — Domain layer.

`ai_allowed` é a regra única de bloqueio da IA; o resto do sistema não decide
status por conta própria.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from modules.billing.domain.plan import Plan

STATUS_TRIALING = "trialing"
STATUS_PENDING_PAYMENT = "pending_payment"
STATUS_ACTIVE = "active"
STATUS_PAST_DUE = "past_due"
STATUS_SUSPENDED = "suspended"
STATUS_CANCELED = "canceled"

STATUSES = (
    STATUS_TRIALING,
    STATUS_PENDING_PAYMENT,
    STATUS_ACTIVE,
    STATUS_PAST_DUE,
    STATUS_SUSPENDED,
    STATUS_CANCELED,
)

PAYMENT_GRACE_PERIOD = timedelta(days=3)
BILLING_PERIOD = timedelta(days=31)


class InvalidSubscriptionError(ValueError):
    pass


@dataclass(frozen=True)
class Subscription:
    tenant_id: str
    plan: Plan
    status: str
    trial_started_at: datetime | None = None
    trial_ends_at: datetime | None = None
    trial_conversation_limit: int | None = None
    custom_monthly_price_cents: int | None = None
    custom_setup_fee_cents: int | None = None
    setup_fee_waived: bool = False
    setup_fee_paid_at: datetime | None = None
    billing_name: str | None = None
    billing_cpf_cnpj: str | None = None
    billing_email: str | None = None
    billing_phone: str | None = None
    billing_postal_code: str | None = None
    billing_address: str | None = None
    billing_address_number: str | None = None
    billing_complement: str | None = None
    billing_province: str | None = None
    billing_city: str | None = None
    asaas_customer_id: str | None = None
    asaas_checkout_id: str | None = None
    asaas_setup_checkout_id: str | None = None
    asaas_subscription_id: str | None = None
    current_period_end: datetime | None = None
    grace_until: datetime | None = None
    cancel_at_period_end: bool = False

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise InvalidSubscriptionError(f"Status inválido: {self.status!r}")
        if self.trial_conversation_limit is not None and self.trial_conversation_limit < 1:
            raise InvalidSubscriptionError("O limite de conversas do teste precisa ser maior que zero.")
        for value in (self.custom_monthly_price_cents, self.custom_setup_fee_cents):
            if value is not None and value < 0:
                raise InvalidSubscriptionError("Preços não podem ser negativos.")

    @property
    def monthly_price_cents(self) -> int:
        """Sob medida: o preço do tenant sobrescreve o do plano."""
        if self.custom_monthly_price_cents is not None:
            return self.custom_monthly_price_cents
        return self.plan.monthly_price_cents

    @property
    def setup_fee_cents(self) -> int:
        if self.custom_setup_fee_cents is not None:
            return self.custom_setup_fee_cents
        return self.plan.setup_fee_cents

    @property
    def setup_fee_due(self) -> bool:
        return not self.setup_fee_waived and self.setup_fee_paid_at is None and self.setup_fee_cents > 0

    @property
    def in_trial(self) -> bool:
        return self.status in (STATUS_TRIALING, STATUS_PENDING_PAYMENT)

    def trial_conversations_left(self, used: int) -> int | None:
        if self.trial_conversation_limit is None:
            return None
        return max(self.trial_conversation_limit - used, 0)

    def ai_allowed(self, now: datetime, trial_conversations_used: int = 0) -> bool:
        if self.in_trial:
            if self.trial_ends_at is None or now >= self.trial_ends_at:
                return False
            left = self.trial_conversations_left(trial_conversations_used)
            return left is None or left > 0
        if self.status == STATUS_ACTIVE:
            if self.cancel_at_period_end and self.current_period_end is not None:
                return now < self.current_period_end
            return True
        if self.status == STATUS_PAST_DUE:
            return self.grace_until is not None and now < self.grace_until
        return False

    def with_changes(self, **changes) -> "Subscription":
        return replace(self, **changes)
