"""Portas do módulo de cobrança (EDI-139) — Application layer."""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from modules.billing.domain.plan import Plan
from modules.billing.domain.subscription import Subscription


class PlanNotFoundError(Exception):
    pass


class TenantNotFoundError(Exception):
    pass


class SubscriptionNotFoundError(Exception):
    pass


class SubscriptionStateError(Exception):
    """Ação não permitida no status atual (vira 409 na API)."""


class BillingGatewayError(Exception):
    """Asaas indisponível ou recusou a chamada (vira 503 na API)."""


@dataclass(frozen=True)
class CheckoutSession:
    id: str
    url: str


class PlanRepository(Protocol):
    def list(self, only_active: bool = False) -> list[Plan]: ...

    def get(self, plan_id: str) -> Plan | None: ...

    def create(self, plan: Plan) -> Plan: ...

    def save(self, plan: Plan) -> Plan: ...


class SubscriptionRepository(Protocol):
    def tenant_exists(self, tenant_id: str) -> bool: ...

    def get(self, tenant_id: str) -> Subscription | None: ...

    def find_by_checkout(self, checkout_id: str) -> Subscription | None: ...

    def find_by_asaas_subscription(self, asaas_subscription_id: str) -> Subscription | None: ...

    def save(self, subscription: Subscription) -> None: ...


class ConversationCounter(Protocol):
    def count_since(self, tenant_id: str, since: datetime) -> int: ...


class BillingEventStore(Protocol):
    def claim(self, event_id: str, event_type: str) -> bool:
        """True se o evento ainda não tinha sido processado (e passa a constar como processado)."""
        ...

    def release(self, event_id: str) -> None:
        """Desfaz o `claim` quando o processamento falha, para o Asaas reenviar."""
        ...


class BillingGateway(Protocol):
    def save_customer(self, subscription: Subscription) -> str:
        """Cria o cliente no Asaas ou atualiza o já existente com os dados de cobrança; devolve o id."""
        ...

    def create_subscription_checkout(
        self, subscription: Subscription, customer_id: str, description: str
    ) -> CheckoutSession: ...

    def create_setup_fee_checkout(
        self, subscription: Subscription, customer_id: str, description: str
    ) -> CheckoutSession: ...

    def inactivate_subscription(self, asaas_subscription_id: str) -> None: ...


class BillingNotifier(Protocol):
    def payment_overdue(self, subscription: Subscription) -> None: ...
