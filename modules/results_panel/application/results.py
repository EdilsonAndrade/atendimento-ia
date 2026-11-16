"""Painel de resultados (D5) — Application layer: portas e casos de uso."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

from modules.results_panel.domain.models import (
    DEFAULT_TIMEZONE,
    ResultsReport,
    build_report,
    normalize_ticket,
    resolve_period,
)


class ResultsRepository(Protocol):
    def timezone(self, tenant_id: str) -> str | None:
        """Fuso do tenant (tenant_presence_settings.timezone)."""

    def events(self, tenant_id: str, start: datetime, end: datetime) -> list[tuple[str, datetime]]:
        """Um evento por linha, só do tenant, com `start <= quando < end`."""

    def data_since(self, tenant_id: str) -> datetime | None:
        """Primeiro registro do tenant nas tabelas de D1 a D4."""

    def get_average_ticket(self, tenant_id: str) -> Decimal | None: ...

    def set_average_ticket(self, tenant_id: str, value: Decimal | None) -> None: ...


class GetResultsUseCase:
    def __init__(self, repository: ResultsRepository, now: Callable[[], datetime] | None = None):
        self._repo = repository
        self._now = now or (lambda: datetime.now(ZoneInfo("UTC")))

    def execute(self, tenant_id: str, start: date | None = None, end: date | None = None) -> ResultsReport:
        tz = self._repo.timezone(tenant_id) or DEFAULT_TIMEZONE
        try:
            today = self._now().astimezone(ZoneInfo(tz)).date()
        except Exception:
            tz = DEFAULT_TIMEZONE
            today = self._now().astimezone(ZoneInfo(tz)).date()
        period = resolve_period(start, end, today, tz)
        start_utc, end_utc = period.bounds_utc()
        since = self._repo.data_since(tenant_id)
        return build_report(
            period, self._repo.events(tenant_id, start_utc, end_utc),
            average_ticket=self._repo.get_average_ticket(tenant_id),
            data_since=since.astimezone(ZoneInfo(tz)).date() if since else None,
        )


class SetAverageTicketUseCase:
    def __init__(self, repository: ResultsRepository):
        self._repo = repository

    def execute(self, tenant_id: str, value) -> Decimal | None:
        ticket = normalize_ticket(value)
        self._repo.set_average_ticket(tenant_id, ticket)
        return ticket
