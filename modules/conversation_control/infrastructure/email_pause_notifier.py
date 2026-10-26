"""Aviso por e-mail quando o anti-loop pausa um contato (EDI-134).

Mesmos destinatários dos avisos de limite (EDI-63): `notification_emails` do
tenant + destinatários globais.
"""
import logging

from modules.conversation_control.domain.settings import ConversationSettings
from modules.tenant_limits.infrastructure.postgres_global_recipients import PostgresGlobalRecipients
from modules.tenant_limits.infrastructure.postgres_tenant_limit_config import PostgresTenantLimitConfig
from modules.tenant_limits.infrastructure.smtp_email_sender import SmtpEmailSender

logger = logging.getLogger(__name__)


class EmailPauseNotifier:
    def __init__(self):
        self._tenant_config = PostgresTenantLimitConfig()
        self._global_recipients = PostgresGlobalRecipients()
        self._email_sender = SmtpEmailSender()

    def notify_anti_loop(self, tenant_id: str, phone: str, replies: int, settings: ConversationSettings) -> None:
        try:
            _, tenant_emails = self._tenant_config.get_limit_and_emails(tenant_id)
            recipients = list(dict.fromkeys([*(tenant_emails or []), *self._global_recipients.list_active_emails()]))
            subject = f"IA pausada para o contato {phone} (possível conversa entre robôs)"
            body = (
                f"Tenant: {tenant_id}\n"
                f"Contato: {phone}\n"
                f"Motivo: a IA enviou {replies} respostas em {settings.auto_reply_window_minutes} minutos "
                f"(limite: {settings.auto_reply_max_count}).\n"
                f"A IA não responderá este contato pelas próximas {settings.auto_reply_pause_hours} horas.\n"
                "Para reativar antes disso, use a lista de contatos pausados no painel admin."
            )
            self._email_sender.send(to=recipients, subject=subject, body=body)
        except Exception as exc:
            logger.error(f"[EDI-134] Falha ao avisar anti-loop (tenant {tenant_id}, contato {phone}): {exc}")
