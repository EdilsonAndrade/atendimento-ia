"""Ports (Protocols) do lembrete de retorno (D4) — Application layer."""
from datetime import date, datetime
from typing import Protocol

from modules.presence_confirmation.domain.booking import BookingRecord
from modules.return_reminder.domain.models import ReturnSettings


class ReturnSettingsRepository(Protocol):
    def list_enabled(self) -> dict[str, ReturnSettings]:
        ...


class ReturnReminderRepository(Protocol):
    def list_past_bookings(self, tenant_id: str, start_from: datetime, start_to: datetime) -> list[BookingRecord]:
        """Agendamentos `agendado`/`confirmado` com início em [start_from, start_to)."""
        ...

    def client_bookings_after(self, tenant_id: str, phone: str | None, email: str | None,
                              after: datetime) -> list[BookingRecord]:
        """Agendamentos do mesmo cliente (8 últimos dígitos do telefone ou e-mail) que
        começam depois de `after`, em `agendado`/`confirmado`/`nao_confirmou`."""
        ...

    def claim(self, tenant_id: str, booking_id: int, servico: str, due: date) -> int | None:
        """INSERT ON CONFLICT (booking_id) DO NOTHING: id do lembrete, ou None se já existe."""
        ...

    def finish(self, reminder_id: int, status: str, channel: str | None = None, reason: str | None = None) -> None:
        ...

    def release(self, reminder_id: int) -> None:
        """Falha transitória: apaga o claim `enviando` (o próximo ciclo tenta de novo)."""
        ...


class WaitlistLookup(Protocol):
    def in_waitlist(self, tenant_id: str, phone: str | None, email: str | None, now: datetime) -> bool:
        ...
