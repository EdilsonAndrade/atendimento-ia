"""Ports (Protocols) da recuperação de leads (D3) — Application layer."""
from datetime import date, datetime
from typing import Protocol

from modules.lead_recovery.domain.recovery import RecoveryEntry, RecoverySettings


class RecoveryQueueRepository(Protocol):
    def list_candidates(self, tenant_ids: list[str], statuses_by_tenant: dict[str, tuple[str, ...]]) -> list[RecoveryEntry]:
        """Entradas `pensando`/`sem_resposta` de conversas de WhatsApp com rascunho, em um
        dos status aceitos para o tenant (aprovado/enviado; + pendente no modo automático)."""
        ...

    def claim_attempt(self, entry_id: int, expected_attempts: int, from_statuses: tuple[str, ...],
                      now: datetime) -> bool:
        """CAS: attempts+1, last_attempt_at=now, status=enviado — só um processo consegue."""
        ...

    def release_attempt(self, entry_id: int, claimed_attempts: int, previous_status: str,
                        previous_last_attempt_at: datetime | None) -> bool:
        """Desfaz o claim depois de uma falha transitória (o próximo ciclo tenta de novo)."""
        ...

    def close(self, entry_id: int, status: str, reason: str) -> bool:
        """Encerra (status encerrado/opt_out) se ainda estiver ativo."""
        ...


class RecoverySettingsRepository(Protocol):
    def get(self, tenant_id: str) -> RecoverySettings | None:
        ...

    def list_enabled(self) -> dict[str, RecoverySettings]:
        ...


class ConversationActivity(Protocol):
    def last_inbound_at(self, tenant_id: str, base_thread_id: str) -> datetime | None:
        ...


class ContactState(Protocol):
    def is_opted_out(self, tenant_id: str, phone: str) -> bool:
        ...

    def is_paused(self, tenant_id: str, phone: str, now: datetime) -> bool:
        """Pausa ativa para atendimento humano ou anti-loop."""
        ...


class CustomerActivity(Protocol):
    def has_active_booking(self, tenant_id: str, phone: str, now: datetime) -> bool:
        ...

    def in_waitlist(self, tenant_id: str, phone: str, now: datetime) -> bool:
        ...


class TenantOffer(Protocol):
    def current_offer(self, tenant_id: str) -> tuple[str | None, date | None]:
        ...


class CustomerNames(Protocol):
    def name_for(self, base_thread_id: str) -> str | None:
        ...
