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
        """Agendamentos `agendado` com início no futuro dos tenants informados."""
        ...

    def list_recent(self, tenant_id: str, since: datetime) -> list[BookingRecord]:
        """Agendamentos do tenant com início, criação ou mudança de status >= `since`."""
        ...

    def claim_request(self, booking_id: int, expected_sent: int, now: datetime) -> bool:
        """Claim atômico do pedido nº expected_sent+1: só um processo consegue
        (UPDATE ... WHERE status='agendado' AND confirmation_requests_sent=expected_sent)."""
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

    def release_claim(self, booking_id: int, claimed_sent: int, previous_last_request_at: datetime | None) -> bool:
        """Desfaz o claim depois de uma falha transitória de envio (o próximo ciclo tenta
        de novo). Compare-and-set: só volta se o contador ainda for `claimed_sent`."""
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
             settings: PresenceSettings) -> SendResult:
        """Envia pelo canal do tenant (Evolution ou Meta) e grava o texto como contexto
        pendente da conversa. Nunca lança: falha vira `SendResult(False, motivo)`."""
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
