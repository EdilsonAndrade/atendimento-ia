"""Adapters simples da recuperação de leads (D3) — Infrastructure layer."""
from datetime import date, datetime


class PausedContactState:
    """`paused_contacts` (EDI-134): opt-out e pausa ativa (atendimento humano/anti-loop)."""

    def __init__(self):
        from modules.conversation_control.infrastructure.postgres_paused_contact_repository import (
            PostgresPausedContactRepository,
        )

        self._repo = PostgresPausedContactRepository()

    def is_opted_out(self, tenant_id: str, phone: str) -> bool:
        from modules.conversation_control.domain.paused_contact import REASON_OPT_OUT

        contact = self._repo.get(tenant_id, phone)
        return contact is not None and contact.reason == REASON_OPT_OUT

    def is_paused(self, tenant_id: str, phone: str, now: datetime) -> bool:
        contact = self._repo.get(tenant_id, phone)
        return contact is not None and contact.is_active(now)


class TenantOfferLookup:
    def current_offer(self, tenant_id: str) -> tuple[str | None, date | None]:
        from modules.tenant.tenant_service import TenantService

        tenant = TenantService().get_tenant_by_id(tenant_id) or {}
        return tenant.get("oferta_vigente_texto"), tenant.get("oferta_vigente_validade")


class SessionSummaryNames:
    def name_for(self, base_thread_id: str) -> str | None:
        try:
            from modules.follow_up.infrastructure.customer_name_lookup import get_customer_name

            return get_customer_name(base_thread_id)
        except Exception:
            return None
