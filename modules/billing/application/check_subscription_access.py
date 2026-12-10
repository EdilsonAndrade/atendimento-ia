"""Checa se a assinatura deixa a IA responder (EDI-139) — Application layer.

Roda junto do limite mensal (EDI-63), antes de qualquer LLM. Tenants sem
assinatura configurada não são afetados. Fail-open: falha de infraestrutura
nunca derruba o atendimento de um tenant.
"""
import logging

from modules.billing.application.ports import ConversationCounter, SubscriptionRepository
from modules.billing.application.subscriptions import Clock, utc_now

logger = logging.getLogger(__name__)


class CheckSubscriptionAccessUseCase:
    def __init__(self, repository: SubscriptionRepository, counter: ConversationCounter, clock: Clock = utc_now):
        self._repository = repository
        self._counter = counter
        self._clock = clock

    def execute(self, tenant_id: str, thread_id: str | None = None) -> bool:
        """True = bloqueado (a IA não responde)."""
        try:
            subscription = self._repository.get(tenant_id)
            if subscription is None:
                return False
            trial_used = 0
            if subscription.in_trial and subscription.trial_conversation_limit and subscription.trial_started_at:
                trial_used = self._counter.count_since(tenant_id, subscription.trial_started_at)
            blocked = not subscription.ai_allowed(self._clock(), trial_used)
            if blocked:
                logger.warning(
                    "SUBSCRIPTION_BLOCKED tenant_id=%s thread_id=%s status=%s", tenant_id, thread_id, subscription.status
                )
            return blocked
        except Exception as exc:
            logger.error(
                "Falha ao checar a assinatura (tenant_id=%s, thread_id=%s): %s — fail-open (não bloqueando).",
                tenant_id, thread_id, exc, exc_info=True,
            )
            return False
