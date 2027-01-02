"""Montagem das dependências da D1 e loop do robô dentro da API.

O robô roda:
- dentro da API, em loop (`start_presence_worker`, a cada PRESENCE_WORKER_INTERVAL_SECONDS,
  padrão 600; PRESENCE_WORKER_ENABLED=false desliga); com várias réplicas/workers do
  uvicorn o loop roda em cada um e o claim atômico no banco garante um envio só;
- ou avulso: `python -m workers.presence_confirmation` (um ciclo e termina).
"""
import asyncio
import logging
import os

from modules.presence_confirmation.application.booking_lifecycle import BookingLifecycleUseCase
from modules.presence_confirmation.application.run_presence_cycle import RunPresenceCycleUseCase

logger = logging.getLogger(__name__)

DEFAULT_PUBLIC_BASE_URL = "https://api.interasisai.com.br"


def link_secret() -> str | None:
    return os.getenv("PRESENCE_LINK_SECRET") or os.getenv("CLIENT_JWT_SECRET") or None


def public_base_url() -> str:
    return os.getenv("PUBLIC_API_BASE_URL", DEFAULT_PUBLIC_BASE_URL)


def build_lifecycle_use_case(with_canceller: bool = False) -> BookingLifecycleUseCase:
    from modules.presence_confirmation.infrastructure.adapters import GoogleCalendarCanceller
    from modules.presence_confirmation.infrastructure.postgres_booking_repository import PostgresBookingRepository
    from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
        PostgresPresenceSettingsRepository,
    )

    return BookingLifecycleUseCase(
        PostgresBookingRepository(),
        PostgresPresenceSettingsRepository(),
        GoogleCalendarCanceller() if with_canceller else None,
    )


def build_cycle_use_case() -> RunPresenceCycleUseCase:
    from modules.presence_confirmation.application.calendar_import import ImportCalendarBookingsUseCase
    from modules.presence_confirmation.infrastructure.adapters import (
        GoogleCalendarCanceller,
        GoogleCalendarEventSource,
        PausedContactOptOutChecker,
        SmtpPresenceEmailSender,
        SystemPromptTextProvider,
        TenantNotificationRecipients,
        TenantServiceDirectory,
        WhatsAppTemplateCatalog,
    )
    from modules.presence_confirmation.infrastructure.postgres_booking_repository import PostgresBookingRepository
    from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
        PostgresPresenceSettingsRepository,
    )
    from modules.presence_confirmation.infrastructure.whatsapp_presence_sender import WhatsAppPresenceSenderAdapter

    bookings = PostgresBookingRepository()
    return RunPresenceCycleUseCase(
        bookings=bookings,
        settings=PostgresPresenceSettingsRepository(),
        whatsapp=WhatsAppPresenceSenderAdapter(),
        email=SmtpPresenceEmailSender(),
        opt_out=PausedContactOptOutChecker(),
        recipients=TenantNotificationRecipients(),
        texts=SystemPromptTextProvider(),
        tenants=TenantServiceDirectory(),
        link_secret=link_secret(),
        public_base_url=public_base_url(),
        templates=WhatsAppTemplateCatalog(),
        canceller=GoogleCalendarCanceller(),
        importer=ImportCalendarBookingsUseCase(bookings, GoogleCalendarEventSource()),
    )


def build_button_handler():
    from modules.presence_confirmation.application.button_handler import PresenceButtonHandler
    from modules.presence_confirmation.infrastructure.adapters import (
        GoogleCalendarCanceller,
        SystemPromptTextProvider,
        TenantServiceDirectory,
    )
    from modules.presence_confirmation.infrastructure.postgres_booking_repository import PostgresBookingRepository
    from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
        PostgresPresenceSettingsRepository,
    )
    from modules.presence_confirmation.infrastructure.whatsapp_presence_sender import WhatsAppPresenceSenderAdapter

    return PresenceButtonHandler(
        bookings=PostgresBookingRepository(),
        settings=PostgresPresenceSettingsRepository(),
        sender=WhatsAppPresenceSenderAdapter(),
        texts=SystemPromptTextProvider(),
        tenants=TenantServiceDirectory(),
        canceller=GoogleCalendarCanceller(),
    )


def build_released_booking_block(tenant_id: str, base_thread_id: str | None) -> str:
    """Bloco do prompt da IA quando o horário do contato foi liberado. Vazio se não houver."""
    from datetime import datetime, timezone

    from modules.presence_confirmation.application.released_context import phone_from_thread, released_booking_block

    phone = phone_from_thread(tenant_id, base_thread_id)
    if phone is None:
        return ""
    from modules.presence_confirmation.infrastructure.adapters import SystemPromptTextProvider
    from modules.presence_confirmation.infrastructure.postgres_booking_repository import PostgresBookingRepository
    from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
        PostgresPresenceSettingsRepository,
    )

    return released_booking_block(
        PostgresBookingRepository(), PostgresPresenceSettingsRepository(), SystemPromptTextProvider(),
        tenant_id, phone, datetime.now(timezone.utc),
    )


_button_handler_registered = False


def register_button_handler() -> None:
    """Liga os cliques `presence:*` ao roteador de botões do EDI-140 (uma vez por processo)."""
    global _button_handler_registered
    if _button_handler_registered:
        return
    from modules.whatsapp_templates.application.button_replies import button_reply_router

    button_reply_router.register(build_button_handler())
    _button_handler_registered = True
    logger.info("[EDI-141] Handler dos botões de confirmação registrado")


def run_cycle_once() -> dict:
    stats = build_cycle_use_case().execute()
    logger.info(f"[D1] Ciclo de confirmação de presença: {stats.as_dict()}")
    for detail in stats.details:
        logger.info(f"[D1] {detail}")
    return stats.as_dict()


_worker_task: asyncio.Task | None = None


async def _loop(interval: float) -> None:
    while True:
        try:
            await asyncio.to_thread(run_cycle_once)
        except Exception as exc:  # o loop nunca morre por causa de um ciclo
            logger.error(f"[D1] Falha no ciclo de confirmação de presença: {exc}")
        try:
            from modules.waitlist.composition import run_waitlist_cycle_once

            await asyncio.to_thread(run_waitlist_cycle_once)  # D2: fila de espera / vagas abertas
        except Exception as exc:
            logger.error(f"[D2] Falha no ciclo da fila de espera: {exc}")
        try:
            from modules.lead_recovery.composition import run_recovery_cycle_once

            await asyncio.to_thread(run_recovery_cycle_once)  # D3: recuperação de quem não agendou
        except Exception as exc:
            logger.error(f"[D3] Falha no ciclo de recuperação: {exc}")
        try:
            from modules.return_reminder.composition import run_return_cycle_once

            await asyncio.to_thread(run_return_cycle_once)  # D4: lembrete de retorno
        except Exception as exc:
            logger.error(f"[D4] Falha no ciclo do lembrete de retorno: {exc}")
        await asyncio.sleep(interval)


def start_presence_worker() -> None:
    global _worker_task
    if os.getenv("PRESENCE_WORKER_ENABLED", "true").lower() == "false":
        logger.info("[D1] Robô de confirmação de presença desligado (PRESENCE_WORKER_ENABLED=false)")
        return
    if _worker_task is not None and not _worker_task.done():
        return
    interval = float(os.getenv("PRESENCE_WORKER_INTERVAL_SECONDS", "600"))
    _worker_task = asyncio.get_running_loop().create_task(_loop(interval))
    logger.info(f"[D1] Robô de confirmação de presença iniciado (a cada {interval:.0f}s)")
