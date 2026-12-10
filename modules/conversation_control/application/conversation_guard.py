"""Decide se a IA responde uma mensagem do lead e trata as mensagens enviadas
pelo próprio número da empresa (EDI-134).

- Opt-out: lead pediu para sair → IA não responde mais aquele contato.
- Pausa humana: atendente respondeu pelo celular → IA pausa no contato. Mensagem
  do lead durante a pausa fica retida; se o humano não responder dentro do
  `grace`, a IA reassume com todo o histórico.
- Anti-loop: mais de N respostas da IA em M minutos → contato pausado X horas
  e o tenant é avisado.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from modules.conversation_control.application.ports import (
    ConversationLog,
    ConversationSettingsRepository,
    PausedContactRepository,
    PauseNotifier,
)
from modules.conversation_control.domain.message_origin import (
    ORIGIN_EXTERNAL,
    ORIGIN_HUMAN,
    classify_evolution_from_me,
)
from modules.conversation_control.domain.opt_out import is_opt_out_request
from modules.conversation_control.domain.paused_contact import (
    REASON_ANTI_LOOP,
    REASON_HUMAN_TAKEOVER,
    REASON_OPT_OUT,
)
from modules.conversation_control.domain.settings import ConversationSettings
from modules.conversation_history.domain.conversation_message import ConversationMessage

logger = logging.getLogger(__name__)

ACTION_REPLY = "reply"
ACTION_HOLD = "hold"
ACTION_BLOCKED = "blocked"

# Janela para reconhecer o eco de uma resposta da própria IA (mesmo texto).
AI_ECHO_WINDOW = timedelta(minutes=10)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class LeadDecision:
    action: str
    reason: str | None = None
    received_at: datetime | None = None
    grace_minutes: int = 0


@dataclass(frozen=True)
class Conversation:
    tenant_id: str
    phone: str
    base_thread_id: str
    active_thread_id: str


class ConversationGuardUseCase:
    def __init__(
        self,
        settings_repository: ConversationSettingsRepository,
        paused_contacts: PausedContactRepository,
        conversation_log: ConversationLog,
        notifier: PauseNotifier,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._settings = settings_repository
        self._paused = paused_contacts
        self._log = conversation_log
        self._notifier = notifier
        self._now = now

    def _settings_for(self, tenant_id: str) -> ConversationSettings:
        return self._settings.get(tenant_id) or ConversationSettings()

    def _save(self, conversation: Conversation, role: str, source: str, text: str, pending: bool) -> datetime:
        message = ConversationMessage(
            tenant_id=conversation.tenant_id,
            base_thread_id=conversation.base_thread_id,
            active_thread_id=conversation.active_thread_id,
            role=role,
            content=text,
            source=source,
        )
        return self._log.save_message(message, pending_context=pending)

    def on_lead_message(self, conversation: Conversation, text: str) -> LeadDecision:
        settings = self._settings_for(conversation.tenant_id)
        now = self._now()

        if is_opt_out_request(text):
            self._paused.upsert(conversation.tenant_id, conversation.phone, REASON_OPT_OUT, None)
            self._save(conversation, "human", "lead", text, pending=False)
            logger.info(f"[EDI-134] Opt-out do contato {conversation.phone} (tenant {conversation.tenant_id})")
            return LeadDecision(ACTION_BLOCKED, REASON_OPT_OUT)

        pause = self._paused.get(conversation.tenant_id, conversation.phone)
        if pause is not None and pause.is_active(now):
            if pause.reason == REASON_HUMAN_TAKEOVER:
                received_at = self._save(conversation, "human", "lead", text, pending=True)
                return LeadDecision(
                    ACTION_HOLD, REASON_HUMAN_TAKEOVER, received_at, settings.human_takeover_grace_minutes
                )
            self._save(conversation, "human", "lead", text, pending=False)
            return LeadDecision(ACTION_BLOCKED, pause.reason)

        window_start = now - timedelta(minutes=settings.auto_reply_window_minutes)
        replies = self._log.count_since(conversation.tenant_id, conversation.base_thread_id, "ai", window_start)
        if replies >= settings.auto_reply_max_count:
            paused_until = now + timedelta(hours=settings.auto_reply_pause_hours)
            self._paused.upsert(conversation.tenant_id, conversation.phone, REASON_ANTI_LOOP, paused_until)
            self._save(conversation, "human", "lead", text, pending=False)
            logger.warning(
                f"[EDI-134] Anti-loop: {replies} respostas em {settings.auto_reply_window_minutes} min "
                f"para {conversation.phone} (tenant {conversation.tenant_id}) — pausado até {paused_until}"
            )
            self._notifier.notify_anti_loop(conversation.tenant_id, conversation.phone, replies, settings)
            return LeadDecision(ACTION_BLOCKED, REASON_ANTI_LOOP)

        return LeadDecision(ACTION_REPLY)

    def on_business_message(
        self,
        conversation: Conversation,
        text: str,
        device_source: str | None = None,
        origin: str | None = None,
    ) -> str:
        """Mensagem enviada pelo número da empresa. No canal oficial `origin` já vem
        definido (eco do app = humano); na Evolution é classificado aqui."""
        now = self._now()
        if origin is None:
            # Eco de resposta da IA ou do pedido de confirmação de presença enviado pelo
            # robô (D1 "presence", D3 "recovery", D4 "retorno") — nenhum dos dois é humano assumindo a conversa.
            is_ai_echo = bool(text) and any(
                self._log.exists_with_content_since(
                    conversation.tenant_id, conversation.base_thread_id, source, text, now - AI_ECHO_WINDOW
                )
                for source in ("ai", "presence", "recovery", "retorno")
            )
            origin = classify_evolution_from_me(device_source, is_ai_echo)

        # Sem texto (mídia): só a pausa importa, não há o que guardar como contexto.
        if origin == ORIGIN_HUMAN:
            settings = self._settings_for(conversation.tenant_id)
            if text:
                self._save(conversation, "ai", "human", text, pending=True)
            self._start_human_takeover(conversation, now + timedelta(minutes=settings.human_takeover_pause_minutes))
        elif origin == ORIGIN_EXTERNAL and text and self._settings_for(conversation.tenant_id).save_external_messages:
            self._save(conversation, "ai", "external", text, pending=True)
        return origin

    def _start_human_takeover(self, conversation: Conversation, paused_until: datetime) -> None:
        current = self._paused.get(conversation.tenant_id, conversation.phone)
        if current is not None and current.is_active(self._now()):
            if current.reason == REASON_OPT_OUT:
                return
            if current.reason == REASON_ANTI_LOOP and current.paused_until and current.paused_until > paused_until:
                return
        self._paused.upsert(conversation.tenant_id, conversation.phone, REASON_HUMAN_TAKEOVER, paused_until)
        logger.info(
            f"[EDI-134] Humano assumiu {conversation.phone} (tenant {conversation.tenant_id}) até {paused_until}"
        )

    def should_resume_after_grace(self, conversation: Conversation, lead_received_at: datetime) -> bool:
        """Lead ficou sem resposta humana durante o grace → IA reassume."""
        if self._log.count_since(conversation.tenant_id, conversation.base_thread_id, ORIGIN_HUMAN, lead_received_at):
            return False
        pause = self._paused.get(conversation.tenant_id, conversation.phone)
        # Mídia do humano não vira mensagem, mas renova a pausa depois do lead.
        if (
            pause is not None
            and pause.reason == REASON_HUMAN_TAKEOVER
            and pause.updated_at is not None
            and pause.updated_at > lead_received_at
        ):
            return False
        if pause is not None and pause.is_active(self._now()) and pause.reason != REASON_HUMAN_TAKEOVER:
            return False
        if pause is not None and pause.reason == REASON_HUMAN_TAKEOVER:
            self._paused.delete(conversation.tenant_id, conversation.phone, REASON_HUMAN_TAKEOVER)
        return True

    def claim_pending_context(self, conversation: Conversation) -> list[ConversationMessage]:
        return self._log.claim_pending_context(conversation.tenant_id, conversation.base_thread_id)

    def record_template_message(self, conversation: Conversation, text: str) -> None:
        """EDI-140: mensagem enviada por template (lembrete, confirmação…). Fica como
        contexto pendente para a IA saber o que foi enviado quando o contato responder;
        `source=template` não conta no anti-loop nem dispara pausa humana."""
        self._save(conversation, "ai", "template", text, pending=True)

    def record_ai_reply(self, conversation: Conversation, text: str) -> None:
        """Resposta da IA ao reassumir: as mensagens do lead já estão gravadas."""
        self._save(conversation, "ai", "ai", text, pending=False)
