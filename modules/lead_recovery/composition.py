"""Montagem das dependências da D3 (recuperação de quem não agendou).

O ciclo roda no mesmo loop do robô da D1 (`start_presence_worker`), depois da D2.
"""
import logging

from modules.lead_recovery.application.run_recovery_cycle import RunRecoveryCycleUseCase

logger = logging.getLogger(__name__)


def build_recovery_cycle_use_case() -> RunRecoveryCycleUseCase:
    from modules.lead_recovery.infrastructure.adapters import (
        PausedContactState,
        SessionSummaryNames,
        TenantOfferLookup,
    )
    from modules.lead_recovery.infrastructure.postgres_repositories import (
        PostgresCustomerActivity,
        PostgresRecoveryQueueRepository,
        PostgresRecoverySettingsRepository,
    )
    from modules.presence_confirmation.infrastructure.adapters import SystemPromptTextProvider
    from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
        PostgresPresenceSettingsRepository,
    )
    from modules.presence_confirmation.infrastructure.whatsapp_presence_sender import (
        ConversationContextStore,
        WhatsAppPresenceSenderAdapter,
    )

    context = ConversationContextStore(source="recovery")
    return RunRecoveryCycleUseCase(
        queue=PostgresRecoveryQueueRepository(),
        settings=PostgresRecoverySettingsRepository(),
        presence_settings=PostgresPresenceSettingsRepository(),
        conversations=context,
        contacts=PausedContactState(),
        customers=PostgresCustomerActivity(),
        offers=TenantOfferLookup(),
        names=SessionSummaryNames(),
        whatsapp=WhatsAppPresenceSenderAdapter(context=context),
        texts=SystemPromptTextProvider(),
    )


def run_recovery_cycle_once() -> dict:
    stats = build_recovery_cycle_use_case().execute()
    logger.info(f"[D3] Ciclo de recuperação: {stats.as_dict()}")
    for detail in stats.details:
        logger.info(f"[D3] {detail}")
    return stats.as_dict()
