"""Contato em que a IA não responde (EDI-134) — Domain layer."""
from dataclasses import dataclass
from datetime import datetime

REASON_HUMAN_TAKEOVER = "human_takeover"
REASON_ANTI_LOOP = "anti_loop"
REASON_OPT_OUT = "opt_out"


@dataclass(frozen=True)
class PausedContact:
    tenant_id: str
    phone: str
    reason: str
    paused_until: datetime | None  # None = indefinido (opt-out)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def is_active(self, now: datetime) -> bool:
        return self.paused_until is None or self.paused_until > now
