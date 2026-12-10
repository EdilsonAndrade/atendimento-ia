"""Aviso por e-mail de pagamento atrasado (EDI-139) — Infrastructure layer.

Vai para o e-mail de cobrança do cliente, os `notification_emails` do tenant e
os destinatários globais (mesmos do aviso de limite do EDI-63).
"""
import logging

from modules.billing.domain.subscription import Subscription
from modules.tenant_limits.infrastructure.postgres_global_recipients import PostgresGlobalRecipients
from modules.tenant_limits.infrastructure.postgres_tenant_limit_config import PostgresTenantLimitConfig
from modules.tenant_limits.infrastructure.smtp_email_sender import SmtpEmailSender

logger = logging.getLogger(__name__)


class EmailBillingNotifier:
    def __init__(self):
        self._tenant_config = PostgresTenantLimitConfig()
        self._global_recipients = PostgresGlobalRecipients()
        self._email_sender = SmtpEmailSender()

    def payment_overdue(self, subscription: Subscription) -> None:
        try:
            _, tenant_emails = self._tenant_config.get_limit_and_emails(subscription.tenant_id)
            recipients = list(
                dict.fromkeys(
                    [
                        *([subscription.billing_email] if subscription.billing_email else []),
                        *(tenant_emails or []),
                        *self._global_recipients.list_active_emails(),
                    ]
                )
            )
            grace = subscription.grace_until.strftime("%d/%m/%Y %H:%M") if subscription.grace_until else "-"
            self._email_sender.send(
                to=recipients,
                subject="InterasisAI Connect: pagamento da assinatura em atraso",
                body=(
                    f"Não conseguimos confirmar o pagamento da assinatura do plano {subscription.plan.name}.\n\n"
                    f"A IA continua atendendo até {grace} (UTC). Depois disso, ela para de responder até o "
                    "pagamento ser confirmado.\n\n"
                    "Confira a cobrança enviada pelo Asaas ou acesse o portal do cliente, aba Assinatura."
                ),
            )
        except Exception as exc:
            logger.error("[EDI-139] Falha ao avisar atraso (tenant %s): %s", subscription.tenant_id, exc)
