"""Ports (Protocols) do módulo waitlist (D2) — Application layer."""
from datetime import datetime
from typing import Protocol

from modules.presence_confirmation.domain.booking import BookingRecord
from modules.waitlist.domain.models import OfferCandidate, SlotOffer, WaitlistEntry, WaitlistSettings


class WaitlistRepository(Protocol):
    def add(self, entry: WaitlistEntry) -> WaitlistEntry:
        ...

    def list_active(self, tenant_id: str, now: datetime) -> list[WaitlistEntry]:
        """Entradas `ativo` não vencidas, por ordem de entrada."""
        ...

    def list_for_client(self, tenant_id: str) -> list[WaitlistEntry]:
        """Entradas `ativo` do tenant (o filtro por cliente é feito na aplicação)."""
        ...

    def get(self, entry_id: int) -> WaitlistEntry | None:
        ...

    def set_status(self, entry_id: int, from_status: str, to_status: str) -> bool:
        ...

    def expire(self, now: datetime) -> int:
        ...


class OfferRepository(Protocol):
    def create_for_booking(self, booking: BookingRecord) -> SlotOffer | None:
        """Abre a oferta da vaga deixada por `booking` (idempotente por source_booking_id)."""
        ...

    def get(self, offer_id: int) -> SlotOffer | None:
        ...

    def list_open(self, tenant_ids: list[str]) -> list[SlotOffer]:
        ...

    def start_round(self, offer_id: int, expected_round: int, now: datetime) -> bool:
        """CAS: só um processo inicia a rodada `expected_round + 1`."""
        ...

    def close(self, offer_id: int, reason: str) -> bool:
        """CAS aberta → encerrada."""
        ...

    def fill(self, offer_id: int, candidate_id: int) -> bool:
        """CAS aberta → preenchida. É a trava do "primeiro sim leva"."""
        ...

    def reopen(self, offer_id: int, candidate_id: int) -> bool:
        """Desfaz `fill` quando a criação do evento falha."""
        ...

    def set_filled_booking(self, offer_id: int, booking_id: int) -> None:
        ...

    def add_candidate(self, candidate: OfferCandidate) -> OfferCandidate | None:
        """None se o cliente já recebeu esta oferta (UNIQUE offer_id + client_key)."""
        ...

    def list_candidates(self, offer_id: int) -> list[OfferCandidate]:
        ...

    def get_candidate(self, candidate_id: int) -> OfferCandidate | None:
        ...

    def set_candidate(self, candidate_id: int, status: str | None = None, channel: str | None = None,
                      link_nonce: str | None = None, sent_at: datetime | None = None) -> None:
        ...

    def expire_round(self, offer_id: int) -> None:
        """Candidatos `ofertado` da rodada anterior → `expirou`."""
        ...

    def list_offered_to_client(self, tenant_id: str) -> list[tuple[OfferCandidate, SlotOffer]]:
        """Candidatos (ofertado/expirou/perdeu) de ofertas do tenant, oferta mais recente primeiro."""
        ...


class WaitlistSettingsRepository(Protocol):
    def get(self, tenant_id: str) -> WaitlistSettings | None:
        ...

    def list_enabled(self) -> dict[str, WaitlistSettings]:
        ...


class BookingCreator(Protocol):
    def create(self, tenant_id: str, start: datetime, end: datetime, summary: str, cliente_nome: str | None,
               cliente_email: str | None, cliente_telefone: str | None,
               base_thread_id: str | None) -> BookingRecord | None:
        """Cria o evento no Google pelo fluxo normal (convite .ics) e grava o registro
        local. None em falha. Nunca lança."""
        ...


class CalendarChecker(Protocol):
    def is_free(self, tenant_id: str, start: datetime, end: datetime) -> bool:
        ...
