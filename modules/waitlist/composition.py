"""Montagem das dependências da D2 (fila de espera e encaixe automático).

O ciclo da fila roda no mesmo loop do robô da D1 (`start_presence_worker`), logo depois
do ciclo de confirmação de presença: assim um `nao_confirmou` vira vaga no mesmo ciclo.
"""
import logging

from modules.waitlist.application.waitlist_service import Messaging, RunWaitlistCycleUseCase, WaitlistUseCase

logger = logging.getLogger(__name__)


def _messaging() -> Messaging:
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
    from modules.presence_confirmation.infrastructure.whatsapp_presence_sender import WhatsAppPresenceSenderAdapter

    return Messaging(
        whatsapp=WhatsAppPresenceSenderAdapter(),
        email=SmtpPresenceEmailSender(),
        opt_out=PausedContactOptOutChecker(),
        recipients=TenantNotificationRecipients(),
        texts=SystemPromptTextProvider(),
        tenants=TenantServiceDirectory(),
        presence_settings=PostgresPresenceSettingsRepository(),
        link_secret=link_secret(),
        public_base_url=public_base_url(),
    )


def waitlist_enabled(tenant_id: str) -> bool:
    from modules.waitlist.infrastructure.postgres_repositories import PostgresWaitlistSettingsRepository

    settings = PostgresWaitlistSettingsRepository().get(tenant_id)
    return bool(settings and settings.enabled)


def build_waitlist_use_case() -> WaitlistUseCase:
    from modules.presence_confirmation.composition import build_lifecycle_use_case
    from modules.presence_confirmation.infrastructure.adapters import GoogleCalendarCanceller
    from modules.presence_confirmation.infrastructure.postgres_booking_repository import PostgresBookingRepository
    from modules.waitlist.infrastructure.google_adapters import GoogleBookingCreator, GoogleCalendarChecker
    from modules.waitlist.infrastructure.postgres_repositories import (
        PostgresOfferRepository,
        PostgresWaitlistRepository,
        PostgresWaitlistSettingsRepository,
    )

    return WaitlistUseCase(
        waitlist=PostgresWaitlistRepository(),
        offers=PostgresOfferRepository(),
        bookings=PostgresBookingRepository(),
        settings=PostgresWaitlistSettingsRepository(),
        creator=GoogleBookingCreator(build_lifecycle_use_case()),
        canceller=GoogleCalendarCanceller(),
        checker=GoogleCalendarChecker(),
        messaging=_messaging(),
    )


def build_waitlist_cycle_use_case() -> RunWaitlistCycleUseCase:
    from modules.presence_confirmation.infrastructure.adapters import GoogleCalendarCanceller
    from modules.presence_confirmation.infrastructure.postgres_booking_repository import PostgresBookingRepository
    from modules.waitlist.infrastructure.google_adapters import GoogleCalendarChecker
    from modules.waitlist.infrastructure.postgres_repositories import (
        PostgresOfferRepository,
        PostgresWaitlistRepository,
        PostgresWaitlistSettingsRepository,
    )

    return RunWaitlistCycleUseCase(
        waitlist=PostgresWaitlistRepository(),
        offers=PostgresOfferRepository(),
        bookings=PostgresBookingRepository(),
        settings=PostgresWaitlistSettingsRepository(),
        canceller=GoogleCalendarCanceller(),
        checker=GoogleCalendarChecker(),
        messaging=_messaging(),
    )


def run_waitlist_cycle_once() -> dict:
    stats = build_waitlist_cycle_use_case().execute()
    logger.info(f"[D2] Ciclo da fila de espera: {stats.as_dict()}")
    for detail in stats.details:
        logger.info(f"[D2] {detail}")
    return stats.as_dict()
