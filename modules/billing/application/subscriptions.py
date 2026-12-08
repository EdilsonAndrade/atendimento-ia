"""Assinatura do tenant: configuração pelo admin e fluxo do cliente (EDI-139) — Application layer."""
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from modules.billing.application.ports import (
    BillingGateway,
    ConversationCounter,
    PlanNotFoundError,
    PlanRepository,
    SubscriptionNotFoundError,
    SubscriptionRepository,
    SubscriptionStateError,
    TenantNotFoundError,
)
from modules.billing.domain.plan import Plan
from modules.billing.domain.subscription import (
    STATUS_ACTIVE,
    STATUS_CANCELED,
    STATUS_PENDING_PAYMENT,
    STATUS_SUSPENDED,
    STATUS_TRIALING,
    InvalidSubscriptionError,
    Subscription,
)

Clock = Callable[[], datetime]

MAX_TRIAL_DAYS = 365
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


@dataclass(frozen=True)
class SubscriptionView:
    subscription: Subscription
    trial_conversations_used: int
    conversations_this_month: int
    ai_enabled: bool
    now: datetime

    @property
    def trial_days_left(self) -> int | None:
        sub = self.subscription
        if not sub.in_trial or sub.trial_ends_at is None:
            return None
        return max(math.ceil((sub.trial_ends_at - self.now).total_seconds() / 86400), 0)

    @property
    def trial_conversations_left(self) -> int | None:
        if not self.subscription.in_trial:
            return None
        return self.subscription.trial_conversations_left(self.trial_conversations_used)


def build_view(subscription: Subscription, counter: ConversationCounter, now: datetime) -> SubscriptionView:
    trial_used = 0
    if subscription.trial_started_at is not None:
        trial_used = counter.count_since(subscription.tenant_id, subscription.trial_started_at)
    month_used = counter.count_since(subscription.tenant_id, month_start(now))
    return SubscriptionView(
        subscription=subscription,
        trial_conversations_used=trial_used,
        conversations_this_month=month_used,
        ai_enabled=subscription.ai_allowed(now, trial_used),
        now=now,
    )


class SubscriptionAdminUseCase:
    def __init__(
        self,
        repository: SubscriptionRepository,
        plans: PlanRepository,
        counter: ConversationCounter,
        clock: Clock = utc_now,
    ):
        self._repository = repository
        self._plans = plans
        self._counter = counter
        self._clock = clock

    def get(self, tenant_id: str) -> SubscriptionView:
        subscription = self._repository.get(tenant_id)
        if subscription is None:
            raise SubscriptionNotFoundError()
        return build_view(subscription, self._counter, self._clock())

    def configure(
        self,
        tenant_id: str,
        plan_id: str,
        trial_days: int | None,
        trial_conversation_limit: int | None,
        custom_monthly_price_cents: int | None,
        custom_setup_fee_cents: int | None,
        setup_fee_waived: bool,
    ) -> SubscriptionView:
        if not self._repository.tenant_exists(tenant_id):
            raise TenantNotFoundError()
        plan = self._plans.get(plan_id)
        if plan is None:
            raise PlanNotFoundError()
        if trial_days is not None and not 0 <= trial_days <= MAX_TRIAL_DAYS:
            raise InvalidSubscriptionError(f"O teste precisa ter de 0 a {MAX_TRIAL_DAYS} dias.")

        now = self._clock()
        current = self._repository.get(tenant_id)
        changes = dict(
            plan=plan,
            custom_monthly_price_cents=custom_monthly_price_cents,
            custom_setup_fee_cents=custom_setup_fee_cents,
            setup_fee_waived=setup_fee_waived,
        )
        if current is None:
            in_trial = bool(trial_days)
            subscription = Subscription(
                tenant_id=tenant_id,
                status=STATUS_TRIALING if in_trial else STATUS_PENDING_PAYMENT,
                trial_started_at=now if in_trial else None,
                trial_ends_at=now + timedelta(days=trial_days) if in_trial else None,
                trial_conversation_limit=trial_conversation_limit if in_trial else None,
                **changes,
            )
        else:
            subscription = current.with_changes(**changes)
            # O teste só muda enquanto o cliente ainda não pagou.
            if current.in_trial and trial_days is not None:
                subscription = subscription.with_changes(
                    status=STATUS_TRIALING if trial_days else current.status,
                    trial_started_at=current.trial_started_at or now,
                    trial_ends_at=now + timedelta(days=trial_days),
                    trial_conversation_limit=trial_conversation_limit,
                )
        self._repository.save(subscription)
        return build_view(subscription, self._counter, now)

    def suspend(self, tenant_id: str) -> SubscriptionView:
        subscription = self._require(tenant_id).with_changes(status=STATUS_SUSPENDED)
        self._repository.save(subscription)
        return build_view(subscription, self._counter, self._clock())

    def reactivate(self, tenant_id: str) -> SubscriptionView:
        current = self._require(tenant_id)
        if current.status != STATUS_SUSPENDED:
            raise SubscriptionStateError("A assinatura não está suspensa.")
        now = self._clock()
        if current.asaas_subscription_id and current.current_period_end and current.current_period_end > now:
            status = STATUS_ACTIVE
        elif current.trial_ends_at and current.trial_ends_at > now:
            status = STATUS_TRIALING
        else:
            status = STATUS_PENDING_PAYMENT
        subscription = current.with_changes(status=status)
        self._repository.save(subscription)
        return build_view(subscription, self._counter, now)

    def _require(self, tenant_id: str) -> Subscription:
        subscription = self._repository.get(tenant_id)
        if subscription is None:
            raise SubscriptionNotFoundError()
        return subscription


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


@dataclass(frozen=True)
class BillingDetails:
    """Dados de cobrança que o Asaas exige do cliente para abrir o checkout."""

    name: str
    cpf_cnpj: str
    email: str
    phone: str
    postal_code: str
    address: str
    address_number: str
    province: str
    city: str
    complement: str = field(default="")

    def validated(self) -> dict:
        """Normaliza e valida; devolve os campos `billing_*` da assinatura."""
        name = (self.name or "").strip()
        cpf_cnpj = _digits(self.cpf_cnpj)
        email = (self.email or "").strip()
        phone = _digits(self.phone)
        postal_code = _digits(self.postal_code)
        if not name:
            raise InvalidSubscriptionError("Informe o nome ou a razão social.")
        if len(cpf_cnpj) not in (11, 14):
            raise InvalidSubscriptionError("Informe um CPF (11 dígitos) ou CNPJ (14 dígitos).")
        if not _EMAIL.match(email):
            raise InvalidSubscriptionError("Informe um e-mail válido.")
        if len(phone) not in (10, 11):
            raise InvalidSubscriptionError("Informe um telefone com DDD.")
        if len(postal_code) != 8:
            raise InvalidSubscriptionError("Informe um CEP com 8 dígitos.")
        required = {
            "o endereço": self.address,
            "o número": self.address_number,
            "o bairro": self.province,
            "a cidade": self.city,
        }
        for label, value in required.items():
            if not (value or "").strip():
                raise InvalidSubscriptionError(f"Informe {label}.")
        return dict(
            billing_name=name,
            billing_cpf_cnpj=cpf_cnpj,
            billing_email=email,
            billing_phone=phone,
            billing_postal_code=postal_code,
            billing_address=self.address.strip(),
            billing_address_number=self.address_number.strip(),
            billing_complement=(self.complement or "").strip() or None,
            billing_province=self.province.strip(),
            billing_city=self.city.strip(),
        )


class ClientSubscriptionUseCase:
    def __init__(
        self,
        repository: SubscriptionRepository,
        plans: PlanRepository,
        counter: ConversationCounter,
        gateway: BillingGateway,
        clock: Clock = utc_now,
    ):
        self._repository = repository
        self._plans = plans
        self._counter = counter
        self._gateway = gateway
        self._clock = clock

    def get(self, tenant_id: str) -> SubscriptionView:
        return build_view(self._require(tenant_id), self._counter, self._clock())

    def plans(self) -> list[Plan]:
        return self._plans.list(only_active=True)

    def start_checkout(self, tenant_id: str, plan_id: str, billing: BillingDetails) -> str:
        current = self._require(tenant_id)
        if current.status not in (STATUS_TRIALING, STATUS_PENDING_PAYMENT, STATUS_CANCELED):
            raise SubscriptionStateError("Esta assinatura não pode ser contratada agora.")
        plan = self._plans.get(plan_id)
        if plan is None or not plan.active:
            raise PlanNotFoundError()

        billing_fields = billing.validated()
        changes = dict(plan=plan, **billing_fields)
        if plan.id != current.plan.id:
            # Preço sob medida vale para o plano em que o admin o definiu.
            changes.update(custom_monthly_price_cents=None, custom_setup_fee_cents=None)
        subscription = current.with_changes(**changes)

        customer_id = self._gateway.save_customer(subscription)
        # Guarda cliente e endereço antes do checkout: se ele falhar, a nova tentativa não duplica o cliente.
        self._repository.save(current.with_changes(asaas_customer_id=customer_id, **billing_fields))
        checkout = self._gateway.create_subscription_checkout(
            subscription, customer_id, f"Plano {plan.name}"
        )
        status = STATUS_PENDING_PAYMENT if subscription.status == STATUS_CANCELED else subscription.status
        if status == STATUS_TRIALING and not subscription.ai_allowed(self._clock()):
            status = STATUS_PENDING_PAYMENT
        self._repository.save(
            subscription.with_changes(
                asaas_customer_id=customer_id,
                asaas_checkout_id=checkout.id,
                status=status,
                cancel_at_period_end=False,
            )
        )
        return checkout.url

    def start_setup_fee_checkout(self, tenant_id: str) -> str:
        subscription = self._require(tenant_id)
        if not subscription.setup_fee_due:
            raise SubscriptionStateError("Não há implantação a pagar.")
        if not subscription.asaas_customer_id:
            raise SubscriptionStateError("Assine um plano antes de pagar a implantação.")
        checkout = self._gateway.create_setup_fee_checkout(
            subscription, subscription.asaas_customer_id, f"Implantação {subscription.plan.name}"
        )
        self._repository.save(subscription.with_changes(asaas_setup_checkout_id=checkout.id))
        return checkout.url

    def cancel(self, tenant_id: str) -> None:
        subscription = self._require(tenant_id)
        if subscription.status != STATUS_ACTIVE or not subscription.asaas_subscription_id:
            raise SubscriptionStateError("Não há assinatura ativa para cancelar.")
        if subscription.cancel_at_period_end:
            return
        self._gateway.inactivate_subscription(subscription.asaas_subscription_id)
        self._repository.save(subscription.with_changes(cancel_at_period_end=True))

    def _require(self, tenant_id: str) -> Subscription:
        subscription = self._repository.get(tenant_id)
        if subscription is None:
            raise SubscriptionNotFoundError()
        return subscription
