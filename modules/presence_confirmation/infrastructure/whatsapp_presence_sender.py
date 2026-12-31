"""Envio do pedido de confirmação pelo WhatsApp do tenant (D1) — Infrastructure layer.

Canal: conexão oficial (Meta) conectada tem prioridade; senão, a instância Evolution
ativa do tenant. Antes de enviar, o texto é gravado em `conversation_messages` como
contexto pendente (`source='presence'`) da conversa `<tenant>:<telefone>`: quando o
cliente responder, o webhook injeta a mensagem no grafo e o agente entende o "sim".
Gravar ANTES do envio também faz o eco `fromMe` da Evolution ser reconhecido como
mensagem da própria IA (e não como humano assumindo a conversa). Se o envio falhar,
a linha é apagada.
"""
import logging
import os
from datetime import datetime, timezone
from typing import Callable

import httpx
import psycopg

from infrastructure.connection import DB_URI
from modules.whatsapp_templates.domain.template import to_send_components
from modules.presence_confirmation.application.ports import SendResult
from modules.presence_confirmation.domain.booking import (
    META_MODE_TEMPLATE,
    META_MODE_TEXT,
    BookingRecord,
    PresenceSettings,
    choose_meta_mode,
)

logger = logging.getLogger(__name__)

MAX_INTERACTIVE_BODY = 1024  # limite da Meta para o texto da mensagem com botões

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "http://evolution-api:8080")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ConversationContextStore:
    """Grava/apaga o pedido de confirmação como contexto pendente da conversa.
    `source`: `presence` (D1/D2) ou `recovery` (D3)."""

    def __init__(self, source: str = "presence"):
        self._source = source

    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0)

    def last_inbound_at(self, tenant_id: str, base_thread_id: str) -> datetime | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT max(created_at) FROM conversation_messages
                    WHERE tenant_id = %s AND base_thread_id = %s AND source = 'lead'
                    """,
                    (tenant_id, base_thread_id),
                )
                row = cur.fetchone()
                return row[0] if row else None

    def add_pending(self, tenant_id: str, base_thread_id: str, text: str) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                # Não usa resolve_active_thread_id: ele renovaria a sessão do cliente.
                cur.execute(
                    "SELECT active_thread_id FROM chat_thread_sessions WHERE base_thread_id = %s",
                    (base_thread_id,),
                )
                row = cur.fetchone()
                active_thread_id = row[0] if row else f"{base_thread_id}#{self._source}"
                cur.execute(
                    """
                    INSERT INTO conversation_messages
                        (tenant_id, base_thread_id, active_thread_id, role, content, source, pending_context)
                    VALUES (%s, %s, %s, 'ai', %s, %s, TRUE)
                    RETURNING id
                    """,
                    (tenant_id, base_thread_id, active_thread_id, text, self._source),
                )
                return cur.fetchone()[0]

    def remove(self, message_id: int) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM conversation_messages WHERE id = %s AND source = %s",
                            (message_id, self._source))


class TenantWhatsAppChannels:
    """Descobre o canal de WhatsApp do tenant."""

    def official(self, tenant_id: str):
        from modules.whatsapp_official.infrastructure.fernet_token_cipher import FernetTokenCipher
        from modules.whatsapp_official.infrastructure.meta_app_config import load_meta_app_config
        from modules.whatsapp_official.infrastructure.meta_graph_gateway import MetaGraphApiGateway
        from modules.whatsapp_official.infrastructure.postgres_official_connection_repository import (
            PostgresOfficialConnectionRepository,
        )

        connection = PostgresOfficialConnectionRepository().get_by_tenant(tenant_id)
        if connection is None or not connection.is_connected or not connection.access_token_encrypted:
            return None
        token = FernetTokenCipher().decrypt(connection.access_token_encrypted)
        return MetaGraphApiGateway(load_meta_app_config()), connection.phone_number_id, token

    def evolution_instance(self, tenant_id: str) -> str | None:
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT instance_name FROM whatsapp_instances
                    WHERE tenant_id = %s AND active = TRUE
                    ORDER BY updated_at DESC NULLS LAST
                    LIMIT 1
                    """,
                    (tenant_id,),
                )
                row = cur.fetchone()
                return row[0] if row else None


class WhatsAppPresenceSenderAdapter:
    def __init__(
        self,
        context: ConversationContextStore | None = None,
        channels: TenantWhatsAppChannels | None = None,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._context = context or ConversationContextStore()
        self._channels = channels or TenantWhatsAppChannels()
        self._now = now

    def send(self, booking: BookingRecord, phone: str, text: str, template_params: list[str],
             settings: PresenceSettings, button_payloads: list[str] | None = None,
             template_text: str | None = None, button_texts: list[str] | None = None) -> SendResult:
        base_thread_id = f"{booking.tenant_id}:{phone}"
        try:
            official = self._channels.official(booking.tenant_id)
        except Exception as exc:
            logger.error(f"[D1] Falha ao ler a conexão oficial do tenant {booking.tenant_id}: {exc}")
            official = None

        if official is not None:
            gateway, phone_number_id, token = official
            mode = choose_meta_mode(
                self._context.last_inbound_at(booking.tenant_id, base_thread_id), self._now(),
                settings.meta_template_name,
            )
            if mode is None:
                return SendResult(False, "meta fora da janela de 24h e sem template configurado")

            # Na janela de 24h vai o texto livre, com os mesmos botões do template.
            buttons = list(zip(button_payloads or [], button_texts or []))

            def _send_meta():
                if mode == META_MODE_TEXT and buttons and len(text) <= MAX_INTERACTIVE_BODY:
                    gateway.send_buttons(phone_number_id, token, phone, text, buttons)
                elif mode == META_MODE_TEXT:
                    gateway.send_text(phone_number_id, token, phone, text)
                elif mode == META_MODE_TEMPLATE:
                    # O gateway recebe os componentes prontos da Meta (EDI-140);
                    # to_send_components monta o corpo e os payloads dos botões (EDI-141).
                    gateway.send_template(
                        phone_number_id, token, phone, settings.meta_template_name,
                        settings.meta_template_language,
                        to_send_components(template_params, button_payloads),
                    )

            history_text = template_text if mode == META_MODE_TEMPLATE and template_text else text
            return self._send_with_context(
                booking.tenant_id, base_thread_id, history_text, _send_meta, f"meta_{mode}"
            )

        instance = self._channels.evolution_instance(booking.tenant_id)
        if not instance:
            return SendResult(False, "tenant sem WhatsApp conectado")

        def _send_evolution():
            response = httpx.post(
                f"{EVOLUTION_API_URL}/message/sendText/{instance}",
                json={"number": phone, "text": text},
                headers={"apikey": EVOLUTION_API_KEY, "Content-Type": "application/json"},
                timeout=15.0,
            )
            if response.status_code not in (200, 201):
                raise RuntimeError(f"Evolution {response.status_code}: {response.text[:200]}")

        return self._send_with_context(booking.tenant_id, base_thread_id, text, _send_evolution, "evolution")

    def reply(self, tenant_id: str, phone: str, text: str,
              buttons: list[tuple[str, str]] | None = None) -> bool:
        """Resposta a um clique (EDI-141): a janela de 24h está aberta pelo próprio clique."""
        base_thread_id = f"{tenant_id}:{phone}"
        try:
            official = self._channels.official(tenant_id)
        except Exception as exc:
            logger.error(f"[EDI-141] Falha ao ler a conexão oficial do tenant {tenant_id}: {exc}")
            official = None
        if official is not None:
            gateway, phone_number_id, token = official

            def _send():
                if buttons:
                    gateway.send_buttons(phone_number_id, token, phone, text, buttons)
                else:
                    gateway.send_text(phone_number_id, token, phone, text)

            return self._send_with_context(tenant_id, base_thread_id, text, _send, "meta_reply").sent

        instance = self._channels.evolution_instance(tenant_id)
        if not instance:
            return False

        def _send_evolution():
            response = httpx.post(
                f"{EVOLUTION_API_URL}/message/sendText/{instance}",
                json={"number": phone, "text": text},
                headers={"apikey": EVOLUTION_API_KEY, "Content-Type": "application/json"},
                timeout=15.0,
            )
            if response.status_code not in (200, 201):
                raise RuntimeError(f"Evolution {response.status_code}: {response.text[:200]}")

        return self._send_with_context(tenant_id, base_thread_id, text, _send_evolution, "evolution_reply").sent

    def _send_with_context(self, tenant_id: str, base_thread_id: str, text: str, send, label: str) -> SendResult:
        message_id = None
        try:
            message_id = self._context.add_pending(tenant_id, base_thread_id, text)
            send()
            logger.info(f"[D1] Pedido de confirmação enviado via {label} para {base_thread_id}")
            return SendResult(True)
        except Exception as exc:
            if message_id is not None:
                try:
                    self._context.remove(message_id)
                except Exception:
                    pass
            logger.error(f"[D1] Falha no envio via {label} para {base_thread_id}: {exc}")
            return SendResult(False, f"{label}: {exc}", transient=True)
