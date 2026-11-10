"""Convite de agenda para o cliente final (spec 020) — Application layer.

Nunca lança: falha no convite não pode desfazer nem derrubar o agendamento /
cancelamento que o chamou (FR-005). O retorno (`InviteResult`) diz se o e-mail
saiu, para a tool informar a IA com a verdade (FR-006).
"""
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from modules.booking_invite.domain.ics_builder import (
    METHOD_CANCEL,
    METHOD_REQUEST,
    InviteEvent,
    build_ics,
)
from modules.booking_invite.infrastructure.smtp_invite_sender import SmtpInviteSender
from modules.observability.interface.logger_factory import get_logger

BUSINESS_TZ = "America/Sao_Paulo"
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


@dataclass(frozen=True)
class InviteResult:
    sent: bool
    email: Optional[str] = None
    reason: Optional[str] = None


def is_valid_email(value: Optional[str]) -> bool:
    return bool(value) and bool(EMAIL_RE.match(value.strip()))


def _to_datetime(value) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(BUSINESS_TZ))
    return parsed


def _format_local(value: datetime) -> str:
    local = value.astimezone(ZoneInfo(BUSINESS_TZ))
    return local.strftime("%d/%m/%Y às %H:%M")


class BookingInviteService:
    def __init__(self, sender: Optional[SmtpInviteSender] = None):
        self._sender = sender or SmtpInviteSender()

    def build_uid(self, seed: str) -> str:
        domain = (self._sender.from_address or "interasis.ai").split("@")[-1]
        return f"{seed}@{domain}"

    def send_invite(
        self,
        uid_seed: str,
        start,
        end,
        summary: str,
        attendee_email: Optional[str],
        attendee_name: Optional[str] = None,
        description: str = "",
        location: str = "",
        business_name: str = "",
        tenant_id: str = "unknown",
        thread_id: str = "unknown",
    ) -> InviteResult:
        return self._send(
            METHOD_REQUEST, 0, uid_seed, start, end, summary, attendee_email, attendee_name,
            description, location, business_name, tenant_id, thread_id,
        )

    def send_cancellation(
        self,
        uid_seed: str,
        start,
        end,
        summary: str,
        attendee_email: Optional[str],
        attendee_name: Optional[str] = None,
        business_name: str = "",
        tenant_id: str = "unknown",
        thread_id: str = "unknown",
    ) -> InviteResult:
        return self._send(
            METHOD_CANCEL, 1, uid_seed, start, end, summary, attendee_email, attendee_name,
            "", "", business_name, tenant_id, thread_id,
        )

    def _send(
        self, method, sequence, uid_seed, start, end, summary, attendee_email, attendee_name,
        description, location, business_name, tenant_id, thread_id,
    ) -> InviteResult:
        logger = get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="booking_invite")
        log_method = "modules.booking_invite.application.booking_invite_service._send"

        if not attendee_email:
            print(f" -> [BOOKING_INVITE_SKIP] tenant_id={tenant_id} method={method} motivo=cliente_sem_email")
            return InviteResult(sent=False, reason="cliente_sem_email")
        email = attendee_email.strip()
        if not is_valid_email(email):
            print(f" -> [BOOKING_INVITE_SKIP] tenant_id={tenant_id} method={method} motivo=email_invalido")
            return InviteResult(sent=False, email=email, reason="email_invalido")
        if not self._sender.configured:
            print(f" -> [BOOKING_INVITE_SKIP] tenant_id={tenant_id} motivo=smtp_nao_configurado")
            return InviteResult(sent=False, email=email, reason="smtp_nao_configurado")

        try:
            start_dt, end_dt = _to_datetime(start), _to_datetime(end)
            event = InviteEvent(
                uid=self.build_uid(uid_seed),
                start=start_dt,
                end=end_dt,
                summary=summary,
                organizer_email=self._sender.from_address,
                organizer_name=self._sender.from_name,
                attendee_email=email,
                attendee_name=attendee_name,
                description=description,
                location=location,
                sequence=sequence,
            )
            ics = build_ics(event, method)
            quando = _format_local(start_dt)
            empresa = f" com {business_name}" if business_name else ""
            saudacao = f"Olá {attendee_name}," if attendee_name else "Olá,"
            if method == METHOD_REQUEST:
                subject = f"Convite: {summary} — {quando}"
                body = (
                    f"{saudacao}\n\nSeu agendamento{empresa} está confirmado para {quando}.\n"
                    "Abra o convite deste e-mail para adicioná-lo à sua agenda.\n\n"
                    f"{self._sender.from_name}"
                )
            else:
                subject = f"Cancelado: {summary} — {quando}"
                body = (
                    f"{saudacao}\n\nSeu agendamento{empresa} de {quando} foi cancelado.\n"
                    "Abra este e-mail para removê-lo da sua agenda.\n\n"
                    f"{self._sender.from_name}"
                )

            self._sender.send(email, attendee_name, subject, body, ics, method)
        except Exception as exc:
            print(f" -> [BOOKING_INVITE_FAIL] tenant_id={tenant_id} method={method} motivo={exc!r}")
            logger.error(
                message=f"Booking invite failed: {exc}",
                method=log_method,
                line=140,
                thread_id=thread_id,
                extra={"method": method, "uid_seed": uid_seed, "error": str(exc)},
            )
            return InviteResult(sent=False, email=email, reason="falha_envio")

        print(f" -> [BOOKING_INVITE_OK] tenant_id={tenant_id} method={method} uid_seed={uid_seed}")
        logger.info(
            message=f"Booking invite sent ({method})",
            method=log_method,
            line=150,
            thread_id=thread_id,
            extra={"method": method, "uid_seed": uid_seed},
        )
        return InviteResult(sent=True, email=email)


def invite_result_text(result: InviteResult, cancel: bool = False) -> str:
    """Texto anexado ao retorno da tool — é o que a IA usa para decidir o que dizer."""
    if result.sent:
        if cancel:
            return f" Um e-mail de cancelamento foi enviado para {result.email} para remover o evento da agenda do cliente."
        return f" Um convite de agenda foi enviado para o e-mail {result.email}; o cliente pode abri-lo para adicionar o evento à agenda dele."
    if result.reason == "cliente_sem_email":
        return " Nenhum convite por e-mail foi enviado (o cliente não informou e-mail)."
    if result.reason == "email_invalido":
        return f" Nenhum convite foi enviado: o e-mail '{result.email}' parece inválido; confirme o e-mail com o cliente."
    return " O convite por e-mail NÃO pôde ser enviado agora; não diga ao cliente que ele recebeu um convite."
