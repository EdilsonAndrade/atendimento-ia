"""Aplica os eventos de webhook do Asaas na assinatura do tenant (EDI-139) — Application layer.

O Asaas entrega cada evento "pelo menos uma vez": o `id` (`evt_...`) é registrado
antes de aplicar e liberado se a aplicação falhar, para o reenvio funcionar.
Campos desconhecidos do payload são ignorados.
"""
import logging
from datetime import datetime, timezone

from modules.billing.application.ports import BillingEventStore, BillingNotifier, SubscriptionRepository
from modules.billing.application.subscriptions import Clock, utc_now
from modules.billing.domain.subscription import (
    BILLING_PERIOD,
    PAYMENT_GRACE_PERIOD,
    STATUS_ACTIVE,
    STATUS_CANCELED,
    STATUS_PAST_DUE,
    STATUS_SUSPENDED,
    Subscription,
)

logger = logging.getLogger(__name__)

PAID_EVENTS = ("PAYMENT_CONFIRMED", "PAYMENT_RECEIVED")
ENDED_EVENTS = ("SUBSCRIPTION_INACTIVATED", "SUBSCRIPTION_DELETED")


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    # O Asaas manda datas sem fuso ("2026-12-07"); tratamos como UTC.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class HandleAsaasEventUseCase:
    def __init__(
        self,
        repository: SubscriptionRepository,
        events: BillingEventStore,
        notifier: BillingNotifier,
        clock: Clock = utc_now,
    ):
        self._repository = repository
        self._events = events
        self._notifier = notifier
        self._clock = clock

    def execute(self, payload: dict) -> None:
        event_id = payload.get("id")
        event_type = payload.get("event") or ""
        if not event_id:
            logger.warning("[EDI-139] Webhook do Asaas sem id de evento (%s) — ignorado.", event_type)
            return
        if not self._events.claim(event_id, event_type):
            logger.info("[EDI-139] Evento %s (%s) já processado — ignorado.", event_id, event_type)
            return
        try:
            self._apply(event_type, payload)
        except Exception:
            self._events.release(event_id)
            raise

    def _apply(self, event_type: str, payload: dict) -> None:
        if event_type == "CHECKOUT_PAID":
            self._checkout_paid(payload.get("checkout") or {})
        elif event_type == "SUBSCRIPTION_CREATED":
            self._subscription_created(payload.get("subscription") or {})
        elif event_type in PAID_EVENTS:
            self._payment_paid(payload.get("payment") or {})
        elif event_type == "PAYMENT_OVERDUE":
            self._payment_overdue(payload.get("payment") or {})
        elif event_type in ENDED_EVENTS:
            self._subscription_ended(payload.get("subscription") or {})

    def _checkout_paid(self, checkout: dict) -> None:
        checkout_id = checkout.get("id")
        subscription = self._repository.find_by_checkout(checkout_id) if checkout_id else None
        if subscription is None:
            logger.warning("[EDI-139] CHECKOUT_PAID de checkout desconhecido: %s", checkout_id)
            return
        now = self._clock()
        if checkout_id == subscription.asaas_setup_checkout_id:
            self._repository.save(subscription.with_changes(setup_fee_paid_at=now))
        else:
            self._activate(subscription, now + BILLING_PERIOD)

    def _subscription_created(self, data: dict) -> None:
        checkout_id = data.get("checkoutSession")
        subscription = self._repository.find_by_checkout(checkout_id) if checkout_id else None
        if subscription is None and data.get("externalReference"):
            subscription = self._repository.get(data["externalReference"])
        if subscription is None or not data.get("id"):
            logger.warning("[EDI-139] SUBSCRIPTION_CREATED sem assinatura local: %s", data.get("id"))
            return
        self._repository.save(subscription.with_changes(asaas_subscription_id=data["id"]))

    def _find_for_payment(self, payment: dict) -> Subscription | None:
        asaas_subscription_id = payment.get("subscription")
        if not asaas_subscription_id:
            return None  # cobrança avulsa (implantação) — tratada pelo CHECKOUT_PAID
        subscription = self._repository.find_by_asaas_subscription(asaas_subscription_id)
        if subscription is None and payment.get("checkoutSession"):
            subscription = self._repository.find_by_checkout(payment["checkoutSession"])
        if subscription is None and payment.get("externalReference"):
            subscription = self._repository.get(payment["externalReference"])
        if subscription is not None and not subscription.asaas_subscription_id:
            subscription = subscription.with_changes(asaas_subscription_id=asaas_subscription_id)
        return subscription

    def _payment_paid(self, payment: dict) -> None:
        subscription = self._find_for_payment(payment)
        if subscription is None:
            return
        due = _parse_date(payment.get("dueDate"))
        period_end = (due or self._clock()) + BILLING_PERIOD
        self._activate(subscription, period_end)

    def _activate(self, subscription: Subscription, period_end: datetime) -> None:
        if subscription.status == STATUS_SUSPENDED:
            # Pagamento chega, mas a suspensão manual do admin prevalece.
            self._repository.save(subscription.with_changes(current_period_end=period_end, grace_until=None))
            return
        current_end = subscription.current_period_end
        self._repository.save(
            subscription.with_changes(
                status=STATUS_ACTIVE,
                current_period_end=max(current_end, period_end) if current_end else period_end,
                grace_until=None,
            )
        )

    def _payment_overdue(self, payment: dict) -> None:
        subscription = self._find_for_payment(payment)
        if subscription is None or subscription.status == STATUS_SUSPENDED:
            return
        updated = subscription.with_changes(status=STATUS_PAST_DUE, grace_until=self._clock() + PAYMENT_GRACE_PERIOD)
        self._repository.save(updated)
        self._notifier.payment_overdue(updated)

    def _subscription_ended(self, data: dict) -> None:
        subscription = self._repository.find_by_asaas_subscription(data.get("id") or "")
        if subscription is None:
            return
        if subscription.cancel_at_period_end:
            return  # cancelado pelo cliente: a IA segue até current_period_end
        self._repository.save(subscription.with_changes(status=STATUS_CANCELED))

