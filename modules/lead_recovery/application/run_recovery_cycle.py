"""Ciclo da recuperação de quem não agendou (D3) — Application layer.

Para cada entrada elegível da `follow_up_queue` (outcome `pensando`/`sem_resposta`, conversa
de WhatsApp, com rascunho):
1. encerra se o cliente respondeu depois da sessão, agendou, entrou na fila de espera, pediu
   opt-out ou a conversa está pausada;
2. senão manda a tentativa 1 (rascunho, ou o texto padrão se o rascunho falar de preço) em
   24 h e a tentativa 2 (texto curto do banco) em 72 h depois da última mensagem do cliente.

Modo aprovação (padrão): só entradas `aprovado` (o PATCH que já existe libera as duas
tentativas). Modo automático: `pendente` também. O claim de cada tentativa é um UPDATE
condicional no contador `attempts`: rodar em paralelo nunca duplica.
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Callable

from modules.lead_recovery.application.ports import (
    ContactState,
    ConversationActivity,
    CustomerActivity,
    CustomerNames,
    RecoveryQueueRepository,
    RecoverySettingsRepository,
    TenantOffer,
)
from modules.lead_recovery.domain.recovery import (
    CLOSE_BOOKED,
    CLOSE_EXPIRED,
    CLOSE_NO_HISTORY,
    CLOSE_OPT_OUT,
    CLOSE_PAUSED,
    CLOSE_REPLIED,
    CLOSE_WAITLIST,
    MODE_AUTOMATIC,
    STEP_EXPIRE,
    STEP_SEND_FIRST,
    STEP_SEND_SECOND,
    RecoveryEntry,
    RecoverySettings,
    draft_is_safe,
    next_step,
)
from modules.presence_confirmation.application.ports import (
    PresenceSettingsRepository,
    TextProvider,
    WhatsAppPresenceSender,
)
from modules.presence_confirmation.application.texts import render
from modules.presence_confirmation.domain.booking import PresenceSettings
from modules.presence_confirmation.domain.schedule import is_quiet

logger = logging.getLogger(__name__)

STATUS_PENDENTE = "pendente"
STATUS_APROVADO = "aprovado"
STATUS_ENVIADO = "enviado"
STATUS_ENCERRADO = "encerrado"
STATUS_OPT_OUT = "opt_out"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def phone_of(base_thread_id: str) -> str | None:
    """Conversa de WhatsApp: '<tenant>:<telefone>' (o mesmo formato do webhook)."""
    from modules.agendamento.tools.google_calendario.ownership import telefone_do_canal

    if not telefone_do_canal(base_thread_id):
        return None
    return base_thread_id.split(":", 1)[1]


@dataclass
class RecoveryCycleStats:
    first_sent: int = 0
    second_sent: int = 0
    closed: int = 0
    not_sent: int = 0
    retry_later: int = 0
    details: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "details"}


class RunRecoveryCycleUseCase:
    def __init__(
        self,
        queue: RecoveryQueueRepository,
        settings: RecoverySettingsRepository,
        presence_settings: PresenceSettingsRepository,
        conversations: ConversationActivity,
        contacts: ContactState,
        customers: CustomerActivity,
        offers: TenantOffer,
        names: CustomerNames,
        whatsapp: WhatsAppPresenceSender,
        texts: TextProvider,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._queue = queue
        self._settings = settings
        self._presence_settings = presence_settings
        self._conversations = conversations
        self._contacts = contacts
        self._customers = customers
        self._offers = offers
        self._names = names
        self._whatsapp = whatsapp
        self._texts = texts
        self._now = now

    def execute(self) -> RecoveryCycleStats:
        stats = RecoveryCycleStats()
        enabled = self._settings.list_enabled()
        if not enabled:
            return stats
        statuses = {t: self._statuses(s) for t, s in enabled.items()}
        for entry in self._queue.list_candidates(list(enabled), statuses):
            try:
                self._process(entry, enabled[entry.tenant_id], statuses[entry.tenant_id], stats)
            except Exception as exc:
                logger.error(f"[D3] Falha na entrada {entry.id} (tenant {entry.tenant_id}): {exc}")
        return stats

    @staticmethod
    def _statuses(settings: RecoverySettings) -> tuple[str, ...]:
        if settings.mode == MODE_AUTOMATIC:
            return (STATUS_PENDENTE, STATUS_APROVADO, STATUS_ENVIADO)
        return (STATUS_APROVADO, STATUS_ENVIADO)

    def _presence(self, tenant_id: str) -> PresenceSettings:
        try:
            return self._presence_settings.get(tenant_id) or PresenceSettings()
        except Exception:
            return PresenceSettings()

    def _close(self, entry: RecoveryEntry, reason: str, stats: RecoveryCycleStats, status: str = STATUS_ENCERRADO):
        if self._queue.close(entry.id, status, reason):
            stats.closed += 1
            stats.details.append(f"entrada {entry.id}: encerrada ({reason})")

    def _process(self, entry: RecoveryEntry, settings: RecoverySettings, statuses: tuple[str, ...],
                 stats: RecoveryCycleStats) -> None:
        if entry.status == STATUS_ENVIADO and entry.attempts == 0:
            return  # marcado como enviado à mão pela recepção: o robô não mexe
        phone = phone_of(entry.base_thread_id)
        if not phone:
            return
        now = self._now()

        # ---- paradas (valem antes de qualquer tentativa)
        last_inbound = self._conversations.last_inbound_at(entry.tenant_id, entry.base_thread_id)
        if last_inbound is None:
            self._close(entry, CLOSE_NO_HISTORY, stats)
            return
        if entry.created_at is not None and last_inbound > entry.created_at:
            self._close(entry, CLOSE_REPLIED, stats)
            return
        if entry.last_attempt_at is not None and last_inbound > entry.last_attempt_at:
            self._close(entry, CLOSE_REPLIED, stats)
            return
        if self._contacts.is_opted_out(entry.tenant_id, phone):
            self._close(entry, CLOSE_OPT_OUT, stats, status=STATUS_OPT_OUT)
            return
        if self._customers.has_active_booking(entry.tenant_id, phone, now):
            self._close(entry, CLOSE_BOOKED, stats)
            return
        if self._customers.in_waitlist(entry.tenant_id, phone, now):
            self._close(entry, CLOSE_WAITLIST, stats)
            return
        if self._contacts.is_paused(entry.tenant_id, phone, now):
            self._close(entry, CLOSE_PAUSED, stats)
            return

        step = next_step(entry, settings, last_inbound, now)
        if step == STEP_EXPIRE:
            self._close(entry, CLOSE_EXPIRED, stats)
            return
        if step not in (STEP_SEND_FIRST, STEP_SEND_SECOND):
            return
        presence = self._presence(entry.tenant_id)
        if is_quiet(now, presence):
            return

        nome = (self._names.name_for(entry.base_thread_id) or "").strip().split(" ")[0] or "tudo bem"
        if step == STEP_SEND_FIRST:
            texto, validade = self._offers.current_offer(entry.tenant_id)
            if draft_is_safe(entry.draft_message, texto, validade, now.date()):
                text = entry.draft_message.strip()
            else:
                text = render(self._texts.get("recovery_first_fallback"), nome=nome)
                stats.details.append(f"entrada {entry.id}: rascunho trocado pelo texto padrão (preço/desconto)")
        else:
            text = render(self._texts.get("recovery_second_attempt"), nome=nome)

        previous_status = entry.status
        if not self._queue.claim_attempt(entry.id, entry.attempts, statuses, now):
            return  # outro processo já mandou esta tentativa
        wa_settings = PresenceSettings(**{
            **presence.as_dict(),
            "meta_template_name": settings.meta_template_name,
            "meta_template_language": settings.meta_template_language,
        })
        result = self._whatsapp.send(SimpleNamespace(tenant_id=entry.tenant_id), phone, text, [nome], wa_settings)
        if result.sent:
            if step == STEP_SEND_FIRST:
                stats.first_sent += 1
            else:
                stats.second_sent += 1
            return
        if result.transient:
            self._queue.release_attempt(entry.id, entry.attempts + 1, previous_status, entry.last_attempt_at)
            stats.retry_later += 1
            stats.details.append(f"entrada {entry.id}: falha transitória ({result.reason}), tenta no próximo ciclo")
            return
        # Sem canal (tenant sem WhatsApp, Meta fora da janela sem template): não insiste.
        self._queue.close(entry.id, STATUS_ENCERRADO, f"não enviado: {result.reason}")
        stats.not_sent += 1
        stats.details.append(f"entrada {entry.id}: não enviado ({result.reason})")
        logger.info(f"[D3] Recuperação não enviada (entrada {entry.id}): {result.reason}")
