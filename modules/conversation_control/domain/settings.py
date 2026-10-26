"""Configurações de controle da conversa por tenant (EDI-134) — Domain layer."""
from dataclasses import dataclass, fields

# Intervalos aceitos (inclusivos) — mesmos do contrato do ticket.
FIELD_RANGES: dict[str, tuple[int, int]] = {
    "auto_reply_max_count": (1, 50),
    "auto_reply_window_minutes": (1, 120),
    "auto_reply_pause_hours": (1, 72),
    "human_takeover_pause_minutes": (1, 1440),
    "human_takeover_grace_minutes": (1, 60),
}

# O cliente (portal) só altera os tempos da pausa humana; o resto é do admin.
CLIENT_EDITABLE_FIELDS = ("human_takeover_pause_minutes", "human_takeover_grace_minutes")


class SettingOutOfRangeError(ValueError):
    def __init__(self, field: str, minimum: int, maximum: int):
        super().__init__(f"{field} deve estar entre {minimum} e {maximum}.")
        self.field = field


@dataclass(frozen=True)
class ConversationSettings:
    save_external_messages: bool = False
    auto_reply_max_count: int = 5
    auto_reply_window_minutes: int = 10
    auto_reply_pause_hours: int = 12
    human_takeover_pause_minutes: int = 30
    human_takeover_grace_minutes: int = 5

    def with_changes(self, changes: dict) -> "ConversationSettings":
        known = {f.name for f in fields(self)}
        values = {**self.__dict__, **{k: v for k, v in changes.items() if k in known and v is not None}}
        for name, (minimum, maximum) in FIELD_RANGES.items():
            if not minimum <= values[name] <= maximum:
                raise SettingOutOfRangeError(name, minimum, maximum)
        return ConversationSettings(**values)

    def as_dict(self) -> dict:
        return dict(self.__dict__)
