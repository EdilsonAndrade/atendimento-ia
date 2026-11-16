"""Montagem das dependências da D4 (lembrete de retorno). Roda no loop do robô da D1."""
import logging

from modules.return_reminder.application.run_return_cycle import RunReturnCycleUseCase

logger = logging.getLogger(__name__)


def build_return_cycle_use_case() -> RunReturnCycleUseCase:
    from modules.presence_confirmation.composition import link_secret, public_base_url
    from modules.presence_confirmation.infrastructure.adapters import (
        PausedContactOptOutChecker,
        SmtpPresenceEmailSender,
        SystemPromptTextProvider,
        TenantNotificationRecipients,
        TenantServiceDirectory,
    )
    from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
        PostgresPresenceSettingsRepository,
    )
    from modules.presence_confirmation.infrastructure.whatsapp_presence_sender import (
        ConversationContextStore,
        WhatsAppPresenceSenderAdapter,
    )
    from modules.return_reminder.infrastructure.postgres_repositories import (
        PostgresReturnReminderRepository,
        PostgresReturnSettingsRepository,
        PostgresWaitlistLookup,
    )
    from modules.waitlist.application.waitlist_service import Messaging

    messaging = Messaging(
        whatsapp=WhatsAppPresenceSenderAdapter(context=ConversationContextStore(source="retorno")),
        email=SmtpPresenceEmailSender(),
        opt_out=PausedContactOptOutChecker(),
        recipients=TenantNotificationRecipients(),
        texts=SystemPromptTextProvider(),
        tenants=TenantServiceDirectory(),
        presence_settings=PostgresPresenceSettingsRepository(),
        link_secret=link_secret(),
        public_base_url=public_base_url(),
    )
    return RunReturnCycleUseCase(
        settings=PostgresReturnSettingsRepository(),
        reminders=PostgresReturnReminderRepository(),
        waitlist=PostgresWaitlistLookup(),
        messaging=messaging,
    )


def run_return_cycle_once() -> dict:
    stats = build_return_cycle_use_case().execute()
    logger.info(f"[D4] Ciclo do lembrete de retorno: {stats.as_dict()}")
    for detail in stats.details:
        logger.info(f"[D4] {detail}")
    return stats.as_dict()
