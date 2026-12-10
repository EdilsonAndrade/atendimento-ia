"""Google Calendar para o encaixe automático (D2) — Infrastructure layer."""
import logging
from datetime import datetime

from modules.presence_confirmation.domain.booking import CHANNEL_SITE, CHANNEL_WHATSAPP, BookingRecord

logger = logging.getLogger(__name__)


def _calendar_id(tenant_id: str) -> tuple[str | None, dict]:
    from modules.tenant.tenant_service import TenantService

    tenant = TenantService().get_tenant_by_id(tenant_id) or {}
    return tenant.get("google_calendar_id"), tenant


def _calendar():
    from modules.google_calendar.google_calendar_service import GoogleCalendarService

    return GoogleCalendarService(service_account_path="credentials.json")


class GoogleCalendarChecker:
    def is_free(self, tenant_id: str, start: datetime, end: datetime) -> bool:
        """Na dúvida (sem agenda, erro na API) responde ocupado: nunca oferta às cegas."""
        try:
            calendar_id, _ = _calendar_id(tenant_id)
            if not calendar_id:
                return False
            return bool(_calendar().check_availability(
                calendar_id=calendar_id, start_time=start, end_time=end, tenant_id=tenant_id, thread_id="waitlist",
            ))
        except Exception as exc:
            logger.error(f"[D2] Falha ao consultar a agenda (tenant {tenant_id}): {exc}")
            return False


class GoogleBookingCreator:
    """Cria o evento pelo mesmo caminho do `agendar_horario`: evento no Google com os dados
    do cliente nas propriedades privadas, registro local (D1) e convite .ics."""

    def __init__(self, lifecycle):
        self._lifecycle = lifecycle

    def create(self, tenant_id: str, start: datetime, end: datetime, summary: str, cliente_nome: str | None,
               cliente_email: str | None, cliente_telefone: str | None,
               base_thread_id: str | None) -> BookingRecord | None:
        try:
            from modules.booking_invite.application.booking_invite_service import BookingInviteService

            calendar_id, tenant = _calendar_id(tenant_id)
            if not calendar_id:
                return None
            calendar = _calendar()
            if not calendar.check_availability(calendar_id=calendar_id, start_time=start, end_time=end,
                                               tenant_id=tenant_id, thread_id="waitlist"):
                return None
            private = {k: v for k, v in {
                "cliente_nome": cliente_nome, "cliente_email": cliente_email, "cliente_telefone": cliente_telefone,
            }.items() if v}
            result = calendar.create_event(
                calendar_id=calendar_id, summary=summary, start_time=start, end_time=end,
                description="Encaixe automático (fila de espera)", tenant_id=tenant_id, thread_id="waitlist",
                private_properties=private,
            )
            event_id = result.get("event_id")
            if not event_id:
                return None
            record = BookingRecord(
                tenant_id=tenant_id, google_event_id=str(event_id), start_at=start, end_at=end, summary=summary,
                cliente_nome=cliente_nome, cliente_email=cliente_email, cliente_telefone=cliente_telefone,
                channel=CHANNEL_WHATSAPP if cliente_telefone else CHANNEL_SITE,
                base_thread_id=base_thread_id, active_thread_id=None,  # nunca liga a outros encaixes
            )
            saved = self._lifecycle.on_created(record) if self._lifecycle else None
            if saved is None:
                logger.error(f"[D2] Evento {event_id} criado no Google mas sem registro local (tenant {tenant_id})")
                saved = record
            if cliente_email:
                BookingInviteService().send_invite(
                    uid_seed=str(event_id), start=start, end=end, summary=summary, attendee_email=cliente_email,
                    attendee_name=cliente_nome, business_name=tenant.get("name") or "",
                    tenant_id=tenant_id, thread_id="waitlist",
                )
            return saved
        except Exception as exc:
            logger.error(f"[D2] Falha ao criar o encaixe (tenant {tenant_id}): {exc}")
            return None
