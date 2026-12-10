"""Adapters Postgres da fila de espera (D2) — Infrastructure layer.

Tabelas da migration 0019_waitlist. As transições de oferta são UPDATE condicionais
(compare-and-set): com várias réplicas rodando, só uma consegue cada mudança.
"""
from datetime import datetime

import psycopg
from psycopg.rows import dict_row

from infrastructure.connection import DB_URI
from modules.presence_confirmation.domain.booking import BookingRecord
from modules.waitlist.domain.models import (
    CAND_EXPIROU,
    CAND_OFERTADO,
    CAND_PERDEU,
    ENTRY_ATIVO,
    ENTRY_VENCIDO,
    OFFER_ABERTA,
    OFFER_ENCERRADA,
    OFFER_PREENCHIDA,
    OfferCandidate,
    SlotOffer,
    WaitlistEntry,
    WaitlistSettings,
    strip_client_name,
)

_ENTRY_COLS = (
    "id, tenant_id, cliente_nome, cliente_telefone, cliente_email, servico, window_start, window_end, "
    "period, base_thread_id, status, expires_at, created_at"
)
_OFFER_COLS = (
    "id, tenant_id, source_booking_id, slot_start, slot_end, servico, status, round, round_started_at, "
    "filled_by_candidate_id, filled_booking_id, closed_reason, created_at"
)
_CAND_COLS = (
    "id, offer_id, kind, waitlist_entry_id, booking_id, client_key, cliente_nome, cliente_telefone, "
    "cliente_email, round, channel, link_nonce, status, sent_at"
)
_SETTINGS_FIELDS = ("enabled", "round_size", "offer_minutes", "waitlist_days", "release_no_shows")


class _Pg:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)

    def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()

    def _one(self, sql: str, params: tuple = ()) -> dict | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchone()

    def _exec(self, sql: str, params: tuple = ()) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.rowcount


class PostgresWaitlistRepository(_Pg):
    def add(self, entry: WaitlistEntry) -> WaitlistEntry:
        row = self._one(
            f"""
            INSERT INTO waitlist_entries (tenant_id, cliente_nome, cliente_telefone, cliente_email, servico,
                window_start, window_end, period, base_thread_id, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {_ENTRY_COLS}
            """,
            (entry.tenant_id, entry.cliente_nome, entry.cliente_telefone, entry.cliente_email, entry.servico,
             entry.window_start, entry.window_end, entry.period, entry.base_thread_id, entry.expires_at),
        )
        return WaitlistEntry(**row)

    def list_active(self, tenant_id: str, now: datetime) -> list[WaitlistEntry]:
        rows = self._all(
            f"""SELECT {_ENTRY_COLS} FROM waitlist_entries
                WHERE tenant_id = %s AND status = %s AND expires_at > %s
                ORDER BY created_at, id LIMIT 1000""",
            (tenant_id, ENTRY_ATIVO, now),
        )
        return [WaitlistEntry(**r) for r in rows]

    def list_for_client(self, tenant_id: str) -> list[WaitlistEntry]:
        rows = self._all(
            f"""SELECT {_ENTRY_COLS} FROM waitlist_entries
                WHERE tenant_id = %s AND status = %s ORDER BY created_at, id LIMIT 2000""",
            (tenant_id, ENTRY_ATIVO),
        )
        return [WaitlistEntry(**r) for r in rows]

    def get(self, entry_id: int) -> WaitlistEntry | None:
        row = self._one(f"SELECT {_ENTRY_COLS} FROM waitlist_entries WHERE id = %s", (entry_id,))
        return WaitlistEntry(**row) if row else None

    def set_status(self, entry_id: int, from_status: str, to_status: str) -> bool:
        return self._exec(
            "UPDATE waitlist_entries SET status = %s, updated_at = now() WHERE id = %s AND status = %s",
            (to_status, entry_id, from_status),
        ) == 1

    def expire(self, now: datetime) -> int:
        return self._exec(
            "UPDATE waitlist_entries SET status = %s, updated_at = now() WHERE status = %s AND expires_at <= %s",
            (ENTRY_VENCIDO, ENTRY_ATIVO, now),
        )


class PostgresOfferRepository(_Pg):
    def create_for_booking(self, booking: BookingRecord) -> SlotOffer | None:
        row = self._one(
            f"""
            INSERT INTO slot_offers (tenant_id, source_booking_id, slot_start, slot_end, servico)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (source_booking_id) DO NOTHING
            RETURNING {_OFFER_COLS}
            """,
            (booking.tenant_id, booking.id, booking.start_at, booking.end_at,
             strip_client_name(booking.summary, booking.cliente_nome)),
        )
        return SlotOffer(**row) if row else None

    def get(self, offer_id: int) -> SlotOffer | None:
        row = self._one(f"SELECT {_OFFER_COLS} FROM slot_offers WHERE id = %s", (offer_id,))
        return SlotOffer(**row) if row else None

    def list_open(self, tenant_ids: list[str]) -> list[SlotOffer]:
        if not tenant_ids:
            return []
        rows = self._all(
            f"""SELECT {_OFFER_COLS} FROM slot_offers WHERE status = %s AND tenant_id = ANY(%s)
                ORDER BY slot_start LIMIT 500""",
            (OFFER_ABERTA, tenant_ids),
        )
        return [SlotOffer(**r) for r in rows]

    def start_round(self, offer_id: int, expected_round: int, now: datetime) -> bool:
        return self._exec(
            """UPDATE slot_offers SET round = round + 1, round_started_at = %s, updated_at = now()
               WHERE id = %s AND status = %s AND round = %s""",
            (now, offer_id, OFFER_ABERTA, expected_round),
        ) == 1

    def close(self, offer_id: int, reason: str) -> bool:
        return self._exec(
            """UPDATE slot_offers SET status = %s, closed_reason = %s, updated_at = now()
               WHERE id = %s AND status = %s""",
            (OFFER_ENCERRADA, reason, offer_id, OFFER_ABERTA),
        ) == 1

    def fill(self, offer_id: int, candidate_id: int) -> bool:
        return self._exec(
            """UPDATE slot_offers SET status = %s, filled_by_candidate_id = %s, updated_at = now()
               WHERE id = %s AND status = %s""",
            (OFFER_PREENCHIDA, candidate_id, offer_id, OFFER_ABERTA),
        ) == 1

    def reopen(self, offer_id: int, candidate_id: int) -> bool:
        return self._exec(
            """UPDATE slot_offers SET status = %s, filled_by_candidate_id = NULL, updated_at = now()
               WHERE id = %s AND status = %s AND filled_by_candidate_id = %s""",
            (OFFER_ABERTA, offer_id, OFFER_PREENCHIDA, candidate_id),
        ) == 1

    def set_filled_booking(self, offer_id: int, booking_id: int) -> None:
        self._exec("UPDATE slot_offers SET filled_booking_id = %s, updated_at = now() WHERE id = %s",
                   (booking_id, offer_id))

    def add_candidate(self, candidate: OfferCandidate) -> OfferCandidate | None:
        row = self._one(
            f"""
            INSERT INTO slot_offer_candidates (offer_id, kind, waitlist_entry_id, booking_id, client_key,
                cliente_nome, cliente_telefone, cliente_email, round)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (offer_id, client_key) DO NOTHING
            RETURNING {_CAND_COLS}
            """,
            (candidate.offer_id, candidate.kind, candidate.waitlist_entry_id, candidate.booking_id,
             candidate.client_key, candidate.cliente_nome, candidate.cliente_telefone, candidate.cliente_email,
             candidate.round),
        )
        return OfferCandidate(**row) if row else None

    def list_candidates(self, offer_id: int) -> list[OfferCandidate]:
        rows = self._all(f"SELECT {_CAND_COLS} FROM slot_offer_candidates WHERE offer_id = %s ORDER BY id",
                         (offer_id,))
        return [OfferCandidate(**r) for r in rows]

    def get_candidate(self, candidate_id: int) -> OfferCandidate | None:
        row = self._one(f"SELECT {_CAND_COLS} FROM slot_offer_candidates WHERE id = %s", (candidate_id,))
        return OfferCandidate(**row) if row else None

    def set_candidate(self, candidate_id: int, status: str | None = None, channel: str | None = None,
                      link_nonce: str | None = None, sent_at: datetime | None = None) -> None:
        self._exec(
            """UPDATE slot_offer_candidates
               SET status = COALESCE(%s, status), channel = COALESCE(%s, channel),
                   link_nonce = COALESCE(%s, link_nonce), sent_at = COALESCE(%s, sent_at)
               WHERE id = %s""",
            (status, channel, link_nonce, sent_at, candidate_id),
        )

    def expire_round(self, offer_id: int) -> None:
        self._exec("UPDATE slot_offer_candidates SET status = %s WHERE offer_id = %s AND status = %s",
                   (CAND_EXPIROU, offer_id, CAND_OFERTADO))

    def list_offered_to_client(self, tenant_id: str) -> list[tuple[OfferCandidate, SlotOffer]]:
        cand_cols = ", ".join(f"c.{c.strip()} AS c_{c.strip()}" for c in _CAND_COLS.split(","))
        offer_cols = ", ".join(f"o.{c.strip()} AS o_{c.strip()}" for c in _OFFER_COLS.split(","))
        rows = self._all(
            f"""SELECT {cand_cols}, {offer_cols}
                FROM slot_offer_candidates c JOIN slot_offers o ON o.id = c.offer_id
                WHERE o.tenant_id = %s AND c.status = ANY(%s) AND o.slot_start > now()
                ORDER BY c.sent_at DESC NULLS LAST, c.id DESC LIMIT 500""",
            (tenant_id, [CAND_OFERTADO, CAND_EXPIROU, CAND_PERDEU]),
        )
        out = []
        for r in rows:
            cand = OfferCandidate(**{k[2:]: v for k, v in r.items() if k.startswith("c_")})
            offer = SlotOffer(**{k[2:]: v for k, v in r.items() if k.startswith("o_")})
            out.append((cand, offer))
        return out


class PostgresWaitlistSettingsRepository(_Pg):
    def get(self, tenant_id: str) -> WaitlistSettings | None:
        row = self._one(f"SELECT {', '.join(_SETTINGS_FIELDS)} FROM tenant_waitlist_settings WHERE tenant_id = %s",
                        (tenant_id,))
        return WaitlistSettings(**row) if row else None

    def list_enabled(self) -> dict[str, WaitlistSettings]:
        rows = self._all(f"SELECT tenant_id, {', '.join(_SETTINGS_FIELDS)} FROM tenant_waitlist_settings WHERE enabled")
        return {r.pop("tenant_id"): WaitlistSettings(**r) for r in rows}

    def save(self, tenant_id: str, settings: WaitlistSettings) -> None:
        values = settings.as_dict()
        cols = ", ".join(_SETTINGS_FIELDS)
        updates = ", ".join(f"{f} = EXCLUDED.{f}" for f in _SETTINGS_FIELDS)
        self._exec(
            f"""INSERT INTO tenant_waitlist_settings (tenant_id, {cols}, updated_at)
                VALUES (%s, {', '.join(['%s'] * len(_SETTINGS_FIELDS))}, now())
                ON CONFLICT (tenant_id) DO UPDATE SET {updates}, updated_at = now()""",
            (tenant_id, *[values[f] for f in _SETTINGS_FIELDS]),
        )
