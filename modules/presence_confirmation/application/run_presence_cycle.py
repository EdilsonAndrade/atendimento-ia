"""Um ciclo do robô de confirmação de presença (D1 / EDI-141) — Application layer.

Para cada tenant com a confirmação ligada: importa os eventos do Google Calendar
(quando há importador) e, para cada agendamento `agendado`, envia o lembrete devido,
o segundo aviso ou marca "não confirmou" (ver domain/schedule.py). Com
`no_response_action = release_slot`, quem não confirmou tem o horário cancelado na
agenda e vira `cancelado` — a fila de espera (D2) oferece a vaga no mesmo loop.

Idempotência: todo envio passa por `claim_request` (compare-and-set no banco) e
toda expiração por `change_status`. Com dois processos rodando o ciclo ao mesmo
tempo, só um ganha o claim — o outro pula o agendamento.

Canal: WhatsApp quando há telefone; se o WhatsApp não puder enviar (Meta fora da
janela sem template, Evolution desconectada, erro) e houver e-mail, cai no e-mail
com links assinados. Sem canal nenhum, registra `none` e não tenta de novo.

Aviso de vaga liberada: vai para quem NÃO respondeu, então a janela de 24h da Meta quase
sempre está fechada. Sai pelo template `release_template_name`; sem ele (ou se falhar), por
e-mail; sem nenhum dos dois, o e-mail à empresa diz que o cliente não foi avisado.
"""
import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from modules.presence_confirmation.application.ports import (
    BookingRepository,
    CalendarCanceller,
    EmailSender,
    NotificationRecipients,
    OptOutChecker,
    PresenceSettingsRepository,
    TemplateCatalog,
    TenantDirectory,
    TextProvider,
    WhatsAppPresenceSender,
)
from modules.presence_confirmation.application.texts import booking_values, render, template_params
from modules.presence_confirmation.domain.booking import (
    META_SERVICE_WINDOW_HOURS,
    NO_RESPONSE_RELEASE_SLOT,
    REQUEST_CHANNEL_EMAIL,
    REQUEST_CHANNEL_NONE,
    REQUEST_CHANNEL_WHATSAPP,
    STATUS_AGENDADO,
    STATUS_CANCELADO,
    STATUS_NAO_CONFIRMOU,
    STATUSES_AWAITING_ACTION,
    THREAD_NO_RESPONSE_RELEASE,
    BookingRecord,
    PresenceSettings,
    Reminder,
    default_template_variables,
    normalize_whatsapp_phone,
)
from modules.presence_confirmation.domain.buttons import build_payload, classify_button
from modules.presence_confirmation.domain.link_token import (
    ACTION_CANCEL,
    ACTION_CONFIRM,
    ACTION_RESCHEDULE,
    build_token,
)
from modules.presence_confirmation.domain.schedule import (
    ACTION_EXPIRE,
    ACTION_FOLLOWUP,
    NextAction,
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
    released: int = 0
    imported: int = 0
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
        templates: TemplateCatalog | None = None,
        canceller: CalendarCanceller | None = None,
        importer=None,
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
        self._templates = templates
        self._canceller = canceller
        self._importer = importer

    def execute(self) -> CycleStats:
        stats = CycleStats()
        enabled = self._settings.list_enabled()
        if not enabled:
            return stats
        now = self._now()
        if self._importer is not None:
            for tenant_id, settings in enabled.items():
                try:
                    stats.imported += self._importer.execute(tenant_id, settings, now)
                except Exception as exc:  # agenda com problema não para o ciclo
                    stats.errors += 1
                    logger.error(f"[EDI-141] Falha ao importar a agenda do tenant {tenant_id}: {exc}")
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
            # Tocou em Cancelar/Remarcar e não terminou: o clique abriu a janela de 24h.
            clicked_at = booking.status_changed_at if booking.status in STATUSES_AWAITING_ACTION else None
            if self._bookings.change_status(
                booking.id, (STATUS_AGENDADO, *STATUSES_AWAITING_ACTION), STATUS_NAO_CONFIRMOU, now
            ):
                stats.expired += 1
                released = settings.no_response_action == NO_RESPONSE_RELEASE_SLOT and self._release(
                    booking, now, stats
                )
                customer_notified = self._notify_released(booking, settings, clicked_at, now) if released else True
                self._notify_no_show(booking, settings, released, customer_notified)
            return

        reminder_index = action.reminder_index
        followup = action == ACTION_FOLLOWUP
        if not self._bookings.claim_request(
            booking.id, booking.confirmation_requests_sent, now, reminder_index=reminder_index, followup=followup
        ):
            stats.skipped_claim += 1
            return
        self._deliver(booking, settings, action, stats=stats)

    def _reminder_for(self, settings: PresenceSettings, action: NextAction, booking: BookingRecord) -> Reminder | None:
        reminders = settings.sorted_reminders()
        if action.reminder_index is not None:
            return reminders[action.reminder_index]
        # Segundo aviso: mesmo template do último lembrete enviado.
        index = max(0, min(booking.reminders_sent, len(reminders)) - 1)
        return reminders[index] if reminders else None

    def _template_send(self, booking: BookingRecord, reminder: Reminder | None, values: dict):
        """(template do lembrete, parâmetros, payloads, corpo renderizado, títulos dos botões)."""
        if reminder is None or not reminder.template_name or self._templates is None:
            return None, [], None, None, None
        info = self._templates.get_approved(booking.tenant_id, reminder.template_name, reminder.template_language)
        if info is None:
            logger.warning(f"[EDI-141] Template {reminder.template_name!r} não aprovado (tenant {booking.tenant_id})")
            return None, [], None, None, None
        variables = reminder.template_variables or default_template_variables(info.variable_count)
        params = template_params(tuple(variables)[: info.variable_count], values)
        payloads = [build_payload(booking.id, classify_button(text)) for text in info.button_texts] or None
        from modules.whatsapp_templates.domain.template import render_body

        return (info.name, info.language), params, payloads, render_body(info.body, params), list(info.button_texts)

    def _deliver(self, booking: BookingRecord, settings: PresenceSettings, action: NextAction, stats: CycleStats) -> None:
        """Só esgota (canal `none`) quando não há canal nenhum. Falha transitória de
        envio (SMTP, rede, Evolution fora do ar) devolve o claim e tenta no próximo ciclo."""
        retry = action == ACTION_FOLLOWUP
        values = booking_values(booking, settings, self._tenants.business_name(booking.tenant_id))
        phone = normalize_whatsapp_phone(booking.cliente_telefone)
        reasons: list[str] = []
        transient = False

        if phone and self._opt_out.is_opted_out(booking.tenant_id, phone):
            self._give_up(booking, stats, f"opt-out do contato {phone}")
            return

        if phone:
            key = "presence_whatsapp_retry" if retry else "presence_whatsapp_request"
            text = self._with_instructions(render(self._texts.get(key), **values), values)
            template, params, payloads, template_text, button_texts = self._template_send(
                booking, self._reminder_for(settings, action, booking), values
            )
            send_settings = PresenceSettings(**{
                **settings.as_dict(),
                "meta_template_name": template[0] if template else None,
                "meta_template_language": template[1] if template else settings.meta_template_language,
            })
            result = self._whatsapp.send(
                booking, phone, text, params, send_settings, button_payloads=payloads, template_text=template_text,
                button_texts=button_texts,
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
                f"link_{link_action}": self._link(booking, link_action, nonce)
                for link_action in (ACTION_CONFIRM, ACTION_RESCHEDULE, ACTION_CANCEL)
            }
            subject = render(self._texts.get("presence_email_subject"), **values)
            body = self._with_instructions(render(self._texts.get("presence_email_body"), **values, **links), values)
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
            self._bookings.release_claim(
                booking.id, claimed_sent, booking.last_request_at,
                previous_reminders_sent=booking.reminders_sent, previous_followup_sent=booking.followup_sent,
            )
            stats.retry_later += 1
            stats.details.append(f"{booking.id}: tenta no próximo ciclo ({'; '.join(reasons)})")
            logger.warning(
                f"[D1] Falha transitória no pedido de confirmação (agendamento {booking.id}): {'; '.join(reasons)}"
            )
            return
        self._give_up(booking, stats, "; ".join(reasons))

    def _with_instructions(self, text: str, values: dict) -> str:
        """Instruções pré-consulta: no lugar de `{instrucoes_trecho}` se o texto tiver; senão no fim."""
        block = render(self._texts.get("presence_instructions_block"), **values) if values.get("instrucoes") else ""
        if "{instrucoes_trecho}" in text:
            return text.replace("{instrucoes_trecho}", block)
        return f"{text}{block}" if block else text

    def _release(self, booking: BookingRecord, now: datetime, stats: CycleStats) -> bool:
        """`release_slot`: cancela na agenda e libera a vaga para o encaixe (D2)."""
        if self._canceller is None or not self._canceller.cancel(booking):
            logger.warning(f"[EDI-141] Não foi possível liberar a vaga do agendamento {booking.id}")
            return False
        if not self._bookings.change_status(
            booking.id, (STATUS_NAO_CONFIRMOU,), STATUS_CANCELADO, now,
            clear_link_nonce=True, thread_id=THREAD_NO_RESPONSE_RELEASE,
        ):
            return False
        stats.released += 1
        return True

    def _notify_released(self, booking: BookingRecord, settings: PresenceSettings, clicked_at: datetime | None,
                         now: datetime) -> bool:
        """Avisa o cliente que o horário foi liberado. False = nenhum canal aceitou o aviso."""
        try:
            return self._send_released(booking, settings, clicked_at, now)
        except Exception as exc:  # a vaga já foi liberada: a empresa precisa saber que o aviso falhou
            logger.error(f"[EDI-141] Falha ao avisar a vaga liberada (agendamento {booking.id}): {exc}")
            return False

    def _send_released(self, booking: BookingRecord, settings: PresenceSettings, clicked_at: datetime | None,
                       now: datetime) -> bool:
        values = booking_values(booking, settings, self._tenants.business_name(booking.tenant_id))
        text = render(self._texts.get("presence_slot_released"), **values)
        phone = normalize_whatsapp_phone(booking.cliente_telefone)
        if phone and booking.last_request_channel == REQUEST_CHANNEL_WHATSAPP:
            if clicked_at is not None and now - clicked_at < timedelta(hours=META_SERVICE_WINDOW_HOURS):
                sent = self._whatsapp.reply(booking.tenant_id, phone, text)
            else:
                sent = self._send_released_whatsapp(booking, settings, phone, text, values)
            if sent:
                return True
        if booking.cliente_email:
            subject = render(self._texts.get("presence_slot_released_email_subject"), **values)
            if self._email.send([booking.cliente_email], subject, text):
                return True
        logger.warning(f"[EDI-141] Cliente não avisado da vaga liberada (agendamento {booking.id})")
        return False

    def _send_released_whatsapp(self, booking: BookingRecord, settings: PresenceSettings, phone: str, text: str,
                                values: dict) -> bool:
        notice = Reminder(
            offset_minutes=0, template_name=settings.release_template_name,
            template_language=settings.release_template_language,
            template_variables=settings.release_template_variables,
        )
        template, params, payloads, template_text, _ = self._template_send(booking, notice, values)
        send_settings = PresenceSettings(**{
            **settings.as_dict(),
            "meta_template_name": template[0] if template else None,
            "meta_template_language": template[1] if template else settings.meta_template_language,
        })
        result = self._whatsapp.send(
            booking, phone, text, params, send_settings, button_payloads=payloads, template_text=template_text,
        )
        if not result.sent:
            logger.warning(f"[EDI-141] Aviso de vaga liberada não saiu pelo WhatsApp: {result.reason}")
        return result.sent

    def _give_up(self, booking: BookingRecord, stats: CycleStats, reason: str) -> None:
        delivered_before = booking.confirmation_requests_sent > 0 and booking.last_request_channel in (
            REQUEST_CHANNEL_WHATSAPP, REQUEST_CHANNEL_EMAIL,
        )
        if delivered_before:
            # Um envio anterior chegou: este fica perdido, mas o canal continua valendo para
            # os próximos e para o "não confirmou" (alerta à clínica / liberar a vaga).
            self._bookings.record_request(booking.id, booking.last_request_channel)
        else:
            self._bookings.record_request(booking.id, REQUEST_CHANNEL_NONE, exhausted=True)
        stats.no_channel += 1
        stats.details.append(f"{booking.id}: {reason}")
        logger.warning(
            f"[D1] Pedido de confirmação não enviado (agendamento {booking.id}, tenant {booking.tenant_id}): {reason}"
        )

    def _link(self, booking: BookingRecord, action: str, nonce: str) -> str:
        token = build_token(self._link_secret, booking.id, action, booking.start_at, nonce)
        return f"{self._public_base_url}/api/v1/presenca/{token}"

    def _notify_no_show(self, booking: BookingRecord, settings: PresenceSettings, released: bool = False,
                        customer_notified: bool = True) -> None:
        try:
            to = self._recipients.for_tenant(booking.tenant_id)
            if not to:
                logger.warning(f"[D1] Tenant {booking.tenant_id} sem destinatários para o aviso de não confirmação")
                return
            values = booking_values(booking, settings, self._tenants.business_name(booking.tenant_id))
            values["nome"] = booking.cliente_nome or "não informado"
            prefix = "presence_no_show_released" if released else "presence_no_show"
            body = render(self._texts.get(f"{prefix}_body"), **values)
            if not customer_notified:
                body += render(self._texts.get("presence_customer_not_notified"), **values)
            self._email.send(to, render(self._texts.get(f"{prefix}_subject"), **values), body)
        except Exception as exc:
            logger.error(f"[D1] Falha ao avisar não confirmação (agendamento {booking.id}): {exc}")
