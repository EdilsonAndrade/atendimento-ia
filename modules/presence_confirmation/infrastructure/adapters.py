"""Adapters simples da D1 (e-mail, opt-out, destinatários, textos, tenant, Google)."""
import logging
import os
import smtplib
from email.mime.text import MIMEText

from modules.presence_confirmation.domain.booking import BookingRecord

logger = logging.getLogger(__name__)


class SmtpPresenceEmailSender:
    """Mesmas variáveis SMTP_* do resto do projeto; devolve se entregou ao servidor."""

    def send(self, to: list[str], subject: str, body: str) -> bool:
        host = os.getenv("SMTP_HOST")
        if not to or not host:
            logger.warning(f"[D1] E-mail '{subject}' não enviado: {'sem destinatário' if not to else 'SMTP_HOST ausente'}")
            return False
        username = os.getenv("SMTP_USERNAME")
        password = os.getenv("SMTP_PASSWORD")
        sender = os.getenv("SMTP_FROM", username or "")
        try:
            message = MIMEText(body, "plain", "utf-8")
            message["Subject"] = subject
            message["From"] = sender
            message["To"] = ", ".join(to)
            with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=10) as smtp:
                if os.getenv("SMTP_USE_TLS", "true").lower() != "false":
                    smtp.starttls()
                if username and password:
                    smtp.login(username, password)
                smtp.sendmail(sender, to, message.as_string())
            return True
        except Exception as exc:
            logger.error(f"[D1] Falha ao enviar e-mail '{subject}': {exc}")
            return False


class PausedContactOptOutChecker:
    def __init__(self):
        from modules.conversation_control.infrastructure.postgres_paused_contact_repository import (
            PostgresPausedContactRepository,
        )

        self._repo = PostgresPausedContactRepository()

    def is_opted_out(self, tenant_id: str, phone: str) -> bool:
        from modules.conversation_control.domain.paused_contact import REASON_OPT_OUT

        contact = self._repo.get(tenant_id, phone)
        return contact is not None and contact.reason == REASON_OPT_OUT


class TenantNotificationRecipients:
    """Mesmos destinatários dos avisos de limite e anti-loop: e-mails do tenant + globais."""

    def for_tenant(self, tenant_id: str) -> list[str]:
        from modules.tenant_limits.infrastructure.postgres_global_recipients import PostgresGlobalRecipients
        from modules.tenant_limits.infrastructure.postgres_tenant_limit_config import PostgresTenantLimitConfig

        _, tenant_emails = PostgresTenantLimitConfig().get_limit_and_emails(tenant_id)
        return list(dict.fromkeys([*(tenant_emails or []), *PostgresGlobalRecipients().list_active_emails()]))


class SystemPromptTextProvider:
    def get(self, key: str) -> str:
        from prompts.system_prompt_loader import carregar_presence_text

        return carregar_presence_text(key)


class TenantServiceDirectory:
    def __init__(self):
        from modules.tenant.tenant_service import TenantService

        self._service = TenantService()

    def business_name(self, tenant_id: str) -> str:
        try:
            tenant = self._service.get_tenant_by_id(tenant_id) or {}
            return tenant.get("name") or ""
        except Exception:
            return ""


class GoogleCalendarCanceller:
    """Cancelamento pelo link do e-mail: apaga no Google e manda o .ics de cancelamento."""

    def cancel(self, booking: BookingRecord) -> bool:
        try:
            from modules.booking_invite.application.booking_invite_service import BookingInviteService
            from modules.google_calendar.google_calendar_service import GoogleCalendarService
            from modules.tenant.tenant_service import TenantService

            tenant = TenantService().get_tenant_by_id(booking.tenant_id) or {}
            calendar_id = tenant.get("google_calendar_id")
            if not calendar_id:
                return False
            result = GoogleCalendarService(service_account_path="credentials.json").delete_event(
                calendar_id=calendar_id, event_id=booking.google_event_id,
                tenant_id=booking.tenant_id, thread_id="presence_link",
            )
            if result.get("status") != "deleted":
                return False
            if booking.cliente_email:
                BookingInviteService().send_cancellation(
                    uid_seed=str(booking.google_event_id),
                    start=booking.start_at,
                    end=booking.end_at,
                    summary=booking.summary or "Agendamento",
                    attendee_email=booking.cliente_email,
                    attendee_name=booking.cliente_nome,
                    business_name=tenant.get("name") or "",
                    tenant_id=booking.tenant_id,
                    thread_id="presence_link",
                )
            return True
        except Exception as exc:
            logger.error(f"[D1] Falha ao cancelar pelo link (agendamento {booking.id}): {exc}")
            return False
