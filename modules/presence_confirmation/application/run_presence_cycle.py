"""Um ciclo do robô de confirmação de presença (D1) — Application layer.

Para cada agendamento `agendado` dos tenants com a confirmação ligada:
1º pedido, 2º pedido ou "não confirmou" (ver domain/schedule.py).

Idempotência: todo envio passa por `claim_request` (compare-and-set no banco) e
toda expiração por `change_status`. Com dois processos rodando o ciclo ao mesmo
tempo, só um ganha o claim — o outro pula o agendamento.

Canal: WhatsApp quando há telefone; se o WhatsApp não puder enviar (Meta fora da
janela sem template, Evolution desconectada, erro) e houver e-mail, cai no e-mail
com links assinados. Sem canal nenhum, registra `none` e não tenta de novo.
"""
import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from modules.presence_confirmation.application.ports import (
    BookingRepository,
    EmailSender,
    NotificationRecipients,
    OptOutChecker,
    PresenceSettingsRepository,
    TenantDirectory,
    TextProvider,
    WhatsAppPresenceSender,
)
from modules.presence_confirmation.application.texts import booking_values, render
from modules.presence_confirmation.domain.booking import (
    REQUEST_CHANNEL_EMAIL,
    REQUEST_CHANNEL_NONE,
    REQUEST_CHANNEL_WHATSAPP,
    STATUS_AGENDADO,
    STATUS_NAO_CONFIRMOU,
    BookingRecord,
    PresenceSettings,
    normalize_whatsapp_phone,
)
from modules.presence_confirmation.domain.link_token import (
    ACTION_CANCEL,
    ACTION_CONFIRM,
    ACTION_RESCHEDULE,
    build_token,
)
from modules.presence_confirmation.domain.schedule import (
    ACTION_EXPIRE,
    ACTION_FIRST_REQUEST,
    ACTION_SECOND_REQUEST,
    next_action,
)

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class CycleStats:
    whatsapp: int = 0
    email: int = 0
    no_channel: int = 0
    expired: int = 0
    retry_later: int = 0
    skipped_claim: int = 0
    errors: int = 0
    details: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "details"}


class RunPresenceCycleUseCase:
    def __init__(
        self,
        bookings: BookingRepository,
        settings: PresenceSettingsRepository,
        whatsapp: WhatsAppPresenceSender,
        email: EmailSender,
        opt_out: OptOutChecker,
        recipients: NotificationRecipients,
        texts: TextProvider,
        tenants: TenantDirectory,
        link_secret: str | None,
        public_base_url: str,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._bookings = bookings
        self._settings = settings
        self._whatsapp = whatsapp
        self._email = email
        self._opt_out = opt_out
        self._recipients = recipients
        self._texts = texts
        self._tenants = tenants
        self._link_secret = link_secret
        self._public_base_url = public_base_url.rstrip("/")
        self._now = now

    def execute(self) -> CycleStats:
        stats = CycleStats()
        enabled = self._settings.list_enabled()
        if not enabled:
            return stats
        now = self._now()
        for booking in self._bookings.list_open(list(enabled), now):
            settings = enabled.get(booking.tenant_id)
            if settings is None:
                continue
            try:
                self._process(booking, settings, now, stats)
            except Exception as exc:  # um agendamento com problema não para o ciclo
                stats.errors += 1
                logger.error(f"[D1] Falha ao processar agendamento {booking.id} (tenant {booking.tenant_id}): {exc}")
        return stats

    def _process(self, booking: BookingRecord, settings: PresenceSettings, now: datetime, stats: CycleStats) -> None:
        action = next_action(booking, settings, now)
        if action is None:
            return
        if action == ACTION_EXPIRE:
            if self._bookings.change_status(booking.id, (STATUS_AGENDADO,), STATUS_NAO_CONFIRMOU, now):
                stats.expired += 1
                self._notify_no_show(booking, settings)
            return

        if not self._bookings.claim_request(booking.id, booking.confirmation_requests_sent, now):
            stats.skipped_claim += 1
            return
        self._deliver(booking, settings, retry=(action == ACTION_SECOND_REQUEST), stats=stats)

    def _deliver(self, booking: BookingRecord, settings: PresenceSettings, retry: bool, stats: CycleStats) -> None:
        """Só esgota (canal `none`) quando não há canal nenhum. Falha transitória de
        envio (SMTP, rede, Evolution fora do ar) devolve o claim e tenta no próximo ciclo."""
        values = booking_values(booking, settings, self._tenants.business_name(booking.tenant_id))
        phone = normalize_whatsapp_phone(booking.cliente_telefone)
        reasons: list[str] = []
        transient = False

        if phone and self._opt_out.is_opted_out(booking.tenant_id, phone):
            self._give_up(booking, stats, f"opt-out do contato {phone}")
            return

        if phone:
            key = "presence_whatsapp_retry" if retry else "presence_whatsapp_request"
            text = render(self._texts.get(key), **values)
            result = self._whatsapp.send(
                booking, phone, text, [values["nome"], values["data"], values["hora"]], settings
            )
            if result.sent:
                self._bookings.record_request(booking.id, REQUEST_CHANNEL_WHATSAPP)
                stats.whatsapp += 1
                return
            reasons.append(f"whatsapp: {result.reason}")
            transient = transient or result.transient

        if booking.cliente_email and self._link_secret:
            nonce = booking.link_nonce or secrets.token_urlsafe(16)
            links = {
                f"link_{action}": self._link(booking, action, nonce)
                for action in (ACTION_CONFIRM, ACTION_RESCHEDULE, ACTION_CANCEL)
            }
            subject = render(self._texts.get("presence_email_subject"), **values)
            body = render(self._texts.get("presence_email_body"), **values, **links)
            if self._email.send([booking.cliente_email], subject, body):
                self._bookings.record_request(booking.id, REQUEST_CHANNEL_EMAIL, link_nonce=nonce)
                stats.email += 1
                return
            reasons.append("email: falha no envio")
            transient = True
        elif booking.cliente_email:
            reasons.append("email: PRESENCE_LINK_SECRET não configurado")
        else:
            reasons.append("sem e-mail")

        if transient:
            claimed_sent = booking.confirmation_requests_sent + 1
            self._bookings.release_claim(booking.id, claimed_sent, booking.last_request_at)
            stats.retry_later += 1
            stats.details.append(f"{booking.id}: tenta no próximo ciclo ({'; '.join(reasons)})")
            logger.warning(
                f"[D1] Falha transitória no pedido de confirmação (agendamento {booking.id}): {'; '.join(reasons)}"
            )
            return
        self._give_up(booking, stats, "; ".join(reasons))

    def _give_up(self, booking: BookingRecord, stats: CycleStats, reason: str) -> None:
        self._bookings.record_request(booking.id, REQUEST_CHANNEL_NONE, exhausted=True)
        stats.no_channel += 1
        stats.details.append(f"{booking.id}: {reason}")
        logger.warning(
            f"[D1] Pedido de confirmação não enviado (agendamento {booking.id}, tenant {booking.tenant_id}): {reason}"
        )

    def _link(self, booking: BookingRecord, action: str, nonce: str) -> str:
        token = build_token(self._link_secret, booking.id, action, booking.start_at, nonce)
        return f"{self._public_base_url}/api/v1/presenca/{token}"

    def _notify_no_show(self, booking: BookingRecord, settings: PresenceSettings) -> None:
        try:
            to = self._recipients.for_tenant(booking.tenant_id)
            if not to:
                logger.warning(f"[D1] Tenant {booking.tenant_id} sem destinatários para o aviso de não confirmação")
                return
            values = booking_values(booking, settings, self._tenants.business_name(booking.tenant_id))
            values["nome"] = booking.cliente_nome or "não informado"
            self._email.send(
                to,
                render(self._texts.get("presence_no_show_subject"), **values),
                render(self._texts.get("presence_no_show_body"), **values),
            )
        except Exception as exc:
            logger.error(f"[D1] Falha ao avisar não confirmação (agendamento {booking.id}): {exc}")
