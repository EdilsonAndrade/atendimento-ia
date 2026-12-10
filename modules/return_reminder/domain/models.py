"""Lembrete de retorno (D4) — Domain layer. Framework-free."""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from modules.waitlist.domain.models import normalize, service_matches

SEND_HOUR = 10  # o lembrete sai às 10 h do dia do retorno, no fuso do tenant
# Robô parado no dia do retorno: ainda manda até 2 dias depois; mais que isso, não manda
# (também evita disparar para atendimentos antigos quando o tenant liga o recurso).
GRACE_DAYS = 2

REMINDER_SENDING = "enviando"
REMINDER_SENT = "enviado"
REMINDER_SKIPPED = "pulado"
REMINDER_NOT_SENT = "nao_enviado"


class SettingOutOfRangeError(ValueError):
    def __init__(self, message: str, field: str):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class ReturnService:
    servico: str
    interval_days: int


@dataclass(frozen=True)
class ReturnSettings:
    enabled: bool = False
    meta_template_name: str | None = None
    meta_template_language: str = "pt_BR"
    services: tuple[ReturnService, ...] = field(default_factory=tuple)

    def with_changes(self, changes: dict) -> "ReturnSettings":
        values = {
            "enabled": self.enabled, "meta_template_name": self.meta_template_name,
            "meta_template_language": self.meta_template_language, "services": self.services,
        }
        for key in ("enabled", "meta_template_name", "meta_template_language"):
            if changes.get(key) is not None:
                values[key] = changes[key]
        if changes.get("services") is not None:
            services, seen = [], set()
            for item in changes["services"]:
                name = (item.get("servico") or "").strip()
                days = int(item.get("interval_days") or 0)
                if not name:
                    raise SettingOutOfRangeError("servico não pode ser vazio.", "services")
                if not 1 <= days <= 730:
                    raise SettingOutOfRangeError("interval_days deve estar entre 1 e 730.", "services")
                if normalize(name) in seen:
                    raise SettingOutOfRangeError(f"serviço repetido: {name}.", "services")
                seen.add(normalize(name))
                services.append(ReturnService(name, days))
            values["services"] = tuple(services)
        return ReturnSettings(**values)

    def as_dict(self) -> dict:
        return {
            "enabled": self.enabled, "meta_template_name": self.meta_template_name,
            "meta_template_language": self.meta_template_language,
            "services": [{"servico": s.servico, "interval_days": s.interval_days} for s in self.services],
        }


def match_service(summary: str | None, client_name: str | None, services) -> ReturnService | None:
    """Serviço do agendamento pela regra de nome da D2 (ignora o nome do cliente no título).
    Mais de um casa: fica o de nome mais longo (o mais específico)."""
    matches = [s for s in services if service_matches(s.servico, summary, ignore=[client_name or ""])]
    return max(matches, key=lambda s: len(normalize(s.servico))) if matches else None


def due_date(start_at: datetime, interval_days: int, timezone_name: str) -> date:
    return start_at.astimezone(ZoneInfo(timezone_name)).date() + timedelta(days=interval_days)


def send_window(due: date, timezone_name: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(timezone_name)
    start = datetime.combine(due, time(SEND_HOUR), tz)
    end = datetime.combine(due + timedelta(days=GRACE_DAYS + 1), time(0), tz)
    return start, end


def is_due(start_at: datetime, interval_days: int, timezone_name: str, now: datetime) -> bool:
    start, end = send_window(due_date(start_at, interval_days, timezone_name), timezone_name)
    return start <= now < end
