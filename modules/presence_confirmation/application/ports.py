"""Ports (Protocols) do módulo presence_confirmation (D1) — Application layer."""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from modules.presence_confirmation.domain.booking import BookingRecord, PresenceSettings


class BookingRepository(Protocol):
    def save(self, record: BookingRecord) -> BookingRecord | None:
        """Insere (idempotente por tenant + google_event_id). Devolve o registro com id,
        ou None se já existia."""
        ...

    def get(self, booking_id: int) -> BookingRecord | None:
        ...

    def get_by_event(self, tenant_id: str, google_event_id: str) -> BookingRecord | None:
        ...

    def list_open(self, tenant_ids: list[str], now: datetime) -> list[BookingRecord]:
        """Agendamentos `agendado` (ou aguardando o fim de Cancelar/Remarcar) com início no futuro."""
        ...

    def list_recent(self, tenant_id: str, since: datetime) -> list[BookingRecord]:
        """Agendamentos do tenant com início, criação ou mudança de status >= `since`."""
        ...

    def claim_request(
        self, booking_id: int, expected_sent: int, now: datetime,
        reminder_index: int | None = None, followup: bool = False,
    ) -> bool:
        """Claim atômico do envio nº expected_sent+1: só um processo consegue
        (UPDATE ... WHERE status='agendado' AND confirmation_requests_sent=expected_sent).
        Grava junto qual envio foi: lembrete `reminder_index` ou o segundo aviso."""
        ...

    def record_request(
        self, booking_id: int, channel: str, link_nonce: str | None = None, exhausted: bool = False
    ) -> None:
        """Grava por onde o pedido saiu. `exhausted` = não tentar de novo."""
        ...

    def change_status(
        self,
        booking_id: int,
        from_statuses: tuple[str, ...],
        to_status: str,
        now: datetime,
        clear_link_nonce: bool = False,
        expected_link_nonce: str | None = None,
        rescheduled_to_event_id: str | None = None,
        thread_id: str | None = None,
    ) -> bool:
        """Troca de status condicional (compare-and-set). False se outro processo já mudou.
        `thread_id` = conversa onde a mudança aconteceu (gravado em `status_thread_id`)."""
        ...

    def set_rescheduled_from(self, booking_id: int, event_id: str) -> None:
        ...

    def release_claim(
        self, booking_id: int, claimed_sent: int, previous_last_request_at: datetime | None,
        previous_reminders_sent: int | None = None, previous_followup_sent: bool | None = None,
    ) -> bool:
        """Desfaz o claim depois de uma falha transitória de envio (o próximo ciclo tenta
        de novo). Compare-and-set: só volta se o contador ainda for `claimed_sent`."""
        ...

    # ---- EDI-141
    def list_between(self, tenant_id: str, start: datetime, end: datetime,
                     statuses: list[str] | None = None) -> list[BookingRecord]:
        """Início em [start, end), opcionalmente filtrado por status interno."""
        ...

    def list_by_source(self, tenant_id: str, source: str, start: datetime, end: datetime) -> list[BookingRecord]:
        ...

    def update_schedule(self, booking_id: int, start_at: datetime, end_at: datetime, summary: str | None,
                        cliente_nome: str | None, cliente_telefone: str | None, cliente_email: str | None,
                        professional: str | None) -> None:
        """Evento importado mudou no Google; horário novo zera a sequência de lembretes."""
        ...

    def last_released(self, tenant_id: str, phone: str, since: datetime) -> BookingRecord | None:
        """Último horário do contato liberado por falta de confirmação desde `since`;
        None se ele já marcou outro depois."""
        ...

    # ---- D2 (fila de espera)
    def list_freed(self, tenant_ids: list[str], since: datetime, min_start: datetime) -> list[BookingRecord]:
        """Cancelados/remarcados desde `since` cujo horário ainda começa depois de `min_start`
        (vagas que abriram)."""
        ...

    def list_wants_earlier(self, tenant_id: str, after_start: datetime) -> list[BookingRecord]:
        """Agendados/confirmados com `wants_earlier` e início depois de `after_start`, por criação."""
        ...

    def set_wants_earlier(self, booking_id: int) -> None:
        ...

    def list_no_shows(self, tenant_ids: list[str], min_start: datetime) -> list[BookingRecord]:
        """`nao_confirmou` com início depois de `min_start`."""
        ...


class PresenceSettingsRepository(Protocol):
    def get(self, tenant_id: str) -> PresenceSettings | None:
        """Configuração do tenant; None = tenant sem linha (usa o padrão: desligado)."""
        ...

    def list_enabled(self) -> dict[str, PresenceSettings]:
        ...

    def save(self, tenant_id: str, settings: PresenceSettings) -> None:
        ...


@dataclass(frozen=True)
class SendResult:
    sent: bool
    reason: str | None = None
    # True = falha de envio (rede, 5xx, Evolution fora do ar): vale tentar de novo.
    # False = não há canal (tenant sem WhatsApp, Meta fora da janela sem template).
    transient: bool = False


class WhatsAppPresenceSender(Protocol):
    def send(self, booking: BookingRecord, phone: str, text: str, template_params: list[str],
             settings: PresenceSettings, button_payloads: list[str] | None = None,
             template_text: str | None = None, button_texts: list[str] | None = None) -> SendResult:
        """Envia pelo canal do tenant (Evolution ou Meta) e grava o texto como contexto
        pendente da conversa. Nunca lança: falha vira `SendResult(False, motivo)`.
        Template: `settings.meta_template_name`, `template_params` por variável e
        `button_payloads` por botão; `template_text` = corpo renderizado (histórico).
        `button_texts` = títulos, usados com os payloads dentro da janela de 24h."""
        ...

    def reply(self, tenant_id: str, phone: str, text: str,
              buttons: list[tuple[str, str]] | None = None) -> bool:
        """Resposta na janela de 24h (cliques em botão). `buttons` = [(payload, título)]
        vira mensagem interativa na Meta. Grava no histórico. Nunca lança."""
        ...


@dataclass(frozen=True)
class TemplateInfo:
    name: str
    language: str
    body: str
    variable_count: int
    button_texts: tuple[str, ...] = ()


class TemplateCatalog(Protocol):
    def get_approved(self, tenant_id: str, name: str, language: str | None = None) -> TemplateInfo | None:
        """Template aprovado do tenant (qualquer idioma se `language` for None)."""
        ...


EVENT_GONE = "gone"


class CalendarEventSource(Protocol):
    def list_events(self, tenant_id: str, start: datetime, end: datetime):
        """Eventos (`CalendarEvent`) da agenda do tenant; None = tenant sem agenda.
        Lança em erro de API (o importador não apaga nada nesse caso)."""
        ...

    def fetch_event(self, tenant_id: str, event_id: str):
        """O evento (`CalendarEvent`, ou None se for de dia inteiro/livre) ou `EVENT_GONE`
        quando foi apagado. Lança em qualquer outro erro (não dá para ter certeza)."""
        ...


class EmailSender(Protocol):
    def send(self, to: list[str], subject: str, body: str) -> bool:
        """True se o e-mail foi entregue ao servidor SMTP. Nunca lança.
        False por falha de envio é tratado como transitório (tenta no próximo ciclo)."""
        ...


class OptOutChecker(Protocol):
    def is_opted_out(self, tenant_id: str, phone: str) -> bool:
        ...


class NotificationRecipients(Protocol):
    def for_tenant(self, tenant_id: str) -> list[str]:
        ...


class TextProvider(Protocol):
    def get(self, key: str) -> str:
        """Texto de `system_prompts` (com fallback local)."""
        ...


class TenantDirectory(Protocol):
    def business_name(self, tenant_id: str) -> str:
        ...


class CalendarCanceller(Protocol):
    def cancel(self, booking: BookingRecord) -> bool:
        """Apaga o evento no Google e envia o .ics de cancelamento. Nunca lança."""
        ...
