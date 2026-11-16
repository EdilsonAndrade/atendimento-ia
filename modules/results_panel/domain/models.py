"""Painel de resultados (D5) — Domain layer.

Os números são contagens de eventos já gravados por D1 a D4. O repositório devolve um
evento por linha (métrica + quando aconteceu); aqui eles viram totais, série semanal e,
só com ticket médio cadastrado, o valor em R$ dos horários recuperados.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "America/Sao_Paulo"
MAX_PERIOD_DAYS = 366
MAX_AVERAGE_TICKET = Decimal("1000000")

# D1 — confirmação de presença (booking_records)
CONFIRMACAO_ENVIADA = "confirmacao_enviada"
CONFIRMADO = "confirmado"
CANCELADO_ANTECIPADO = "cancelado_antecipado"
NAO_CONFIRMOU = "nao_confirmou"
# D2 — fila de espera e adiantar (slot_offers / slot_offer_candidates)
VAGA_ABERTA = "vaga_aberta"
PREENCHIDA_FILA = "preenchida_fila"
PREENCHIDA_ADIANTAR = "preenchida_adiantar"
# D3 — recuperação de leads (follow_up_queue)
LEAD_CONTATADO = "lead_contatado"
LEAD_RESPONDEU = "lead_respondeu"
LEAD_AGENDOU = "lead_agendou"
# D4 — lembrete de retorno (return_reminders)
RETORNO_ENVIADO = "retorno_enviado"
RETORNO_AGENDOU = "retorno_agendou"

METRICS = (
    CONFIRMACAO_ENVIADA, CONFIRMADO, CANCELADO_ANTECIPADO, NAO_CONFIRMOU,
    VAGA_ABERTA, PREENCHIDA_FILA, PREENCHIDA_ADIANTAR,
    LEAD_CONTATADO, LEAD_RESPONDEU, LEAD_AGENDOU,
    RETORNO_ENVIADO, RETORNO_AGENDOU,
)
# "Horários recuperados" = preenchimentos (fila + adiantar) + agendamentos vindos da
# recuperação de leads e do lembrete de retorno.
RECOVERED_METRICS = (PREENCHIDA_FILA, PREENCHIDA_ADIANTAR, LEAD_AGENDOU, RETORNO_AGENDOU)


class InvalidPeriodError(ValueError):
    pass


class InvalidTicketError(ValueError):
    pass


@dataclass(frozen=True)
class Period:
    """Período em dias locais do tenant, com as duas pontas incluídas."""

    start: date
    end: date
    timezone: str = DEFAULT_TIMEZONE

    def bounds_utc(self) -> tuple[datetime, datetime]:
        """[início do primeiro dia, início do dia seguinte ao último) no fuso do tenant."""
        tz = ZoneInfo(self.timezone)
        return (datetime.combine(self.start, time.min, tz),
                datetime.combine(self.end + timedelta(days=1), time.min, tz))


def resolve_period(start: date | None, end: date | None, today: date, timezone: str = DEFAULT_TIMEZONE) -> Period:
    """Padrão: do dia 1 do mês atual até hoje. Só `start`: até hoje (ou fim do mês, se for outro mês)."""
    try:
        ZoneInfo(timezone)
    except Exception:
        timezone = DEFAULT_TIMEZONE
    if start is None and end is None:
        return Period(today.replace(day=1), today, timezone)
    if start is None:
        start = end.replace(day=1)
    if end is None:
        end = today if start <= today else start
    if end < start:
        raise InvalidPeriodError("A data final não pode ser anterior à inicial.")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise InvalidPeriodError(f"O período pode ter no máximo {MAX_PERIOD_DAYS} dias.")
    return Period(start, end, timezone)


def normalize_ticket(value) -> Decimal | None:
    """None/0 apagam o ticket médio; negativo, absurdo ou não numérico é rejeitado."""
    if value is None:
        return None
    try:
        ticket = Decimal(str(value))
    except Exception:
        raise InvalidTicketError("Ticket médio inválido.")
    if not ticket.is_finite() or ticket < 0 or ticket >= MAX_AVERAGE_TICKET:
        raise InvalidTicketError("Ticket médio deve ser um valor entre 0 e 999.999,99.")
    if ticket == 0:
        return None
    return ticket.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def week_start(day: date) -> date:
    """Semana começa na segunda-feira."""
    return day - timedelta(days=day.weekday())


@dataclass(frozen=True)
class WeekPoint:
    week_start: date
    recuperados: int
    confirmados: int


@dataclass(frozen=True)
class ResultsReport:
    period: Period
    totals: dict[str, int]
    recuperados: int
    weekly: list[WeekPoint]
    average_ticket: Decimal | None = None
    valor_recuperado: Decimal | None = None
    data_since: date | None = None
    breakdown: dict[str, int] = field(default_factory=dict)


def build_report(period: Period, events: list[tuple[str, datetime]], average_ticket: Decimal | None = None,
                 data_since: date | None = None) -> ResultsReport:
    tz = ZoneInfo(period.timezone)
    totals = Counter({m: 0 for m in METRICS})
    weeks: dict[date, Counter] = {}
    w = week_start(period.start)
    while w <= period.end:
        weeks[w] = Counter()
        w += timedelta(days=7)
    for metric, occurred_at in events:
        if metric not in totals:
            continue
        local_day = occurred_at.astimezone(tz).date()
        if not (period.start <= local_day <= period.end):
            continue
        totals[metric] += 1
        weeks[week_start(local_day)][metric] += 1
    recuperados = sum(totals[m] for m in RECOVERED_METRICS)
    weekly = [WeekPoint(ws, sum(c[m] for m in RECOVERED_METRICS), c[CONFIRMADO]) for ws, c in weeks.items()]
    valor = (average_ticket * recuperados).quantize(Decimal("0.01")) if average_ticket else None
    return ResultsReport(
        period=period, totals=dict(totals), recuperados=recuperados, weekly=weekly,
        average_ticket=average_ticket if average_ticket else None, valor_recuperado=valor, data_since=data_since,
        breakdown={m: totals[m] for m in RECOVERED_METRICS},
    )
