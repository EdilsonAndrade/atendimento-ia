from datetime import datetime
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
import psycopg
import asyncio
import logging
import os
import httpx
from typing import Protocol
from infrastructure.connection import DB_URI, get_db_connection
from modules.ia.agent_graph import get_compiled_graph, invoke_graph_limited
from modules.ia.thread_session import resolve_active_thread_id
from modules.billing.application.check_subscription_access import CheckSubscriptionAccessUseCase
from modules.billing.infrastructure.postgres_billing_repositories import (
    PostgresConversationCounter,
    PostgresSubscriptionRepository,
)
from modules.tenant_limits.application.check_tenant_limit import CheckTenantLimitUseCase
from modules.tenant_limits.application.notify_usage_milestones import NotifyUsageMilestonesUseCase
from modules.tenant_limits.infrastructure.postgres_global_recipients import PostgresGlobalRecipients
from modules.tenant_limits.infrastructure.postgres_notification_claim import PostgresNotificationClaim
from modules.tenant_limits.infrastructure.postgres_tenant_limit_config import PostgresTenantLimitConfig
from modules.tenant_limits.infrastructure.postgres_usage_counter import PostgresUsageCounter
from modules.tenant_limits.infrastructure.smtp_email_sender import SmtpEmailSender
from modules.conversation_history.application.record_conversation_turn import RecordConversationTurnUseCase
from modules.conversation_history.infrastructure.postgres_conversation_message_repository import (
    PostgresConversationMessageRepository,
)
from modules.conversation_control.application.conversation_guard import (
    ACTION_HOLD,
    ACTION_REPLY,
    Conversation,
    ConversationGuardUseCase,
)
from modules.conversation_control.infrastructure.email_pause_notifier import EmailPauseNotifier
from modules.conversation_control.infrastructure.postgres_conversation_settings_repository import (
    PostgresConversationSettingsRepository,
)
from modules.conversation_control.infrastructure.postgres_paused_contact_repository import (
    PostgresPausedContactRepository,
)
from modules.conversation_history.domain.conversation_message import ConversationMessage
from modules.presence_confirmation.application.graph_context import pending_to_graph_messages
from dotenv import load_dotenv
from modules.observability.interface.logger_factory import get_logger
load_dotenv()  # Carrega variáveis de ambiente do arquivo .env
logger = logging.getLogger("whatsapp_webhook")

MESSAGE_PROCESSING_GAP_SECONDS = float(os.getenv("WHATSAPP_MESSAGE_GAP_SECONDS", "1.0"))
_conversation_locks: dict[str, asyncio.Lock] = {}
_conversation_last_finished_at: dict[str, float] = {}

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "http://evolution-api:8080")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "SuaChaveGlobalSuperSegura123")

headers_global = {
    "apikey": EVOLUTION_API_KEY,
    "Content-Type": "application/json"
}

try:
    graph_app = get_compiled_graph()
except Exception as e:
    print(f"⚠️ Alerta: Erro ao inicializar o grafo com PostgresSaver: {e}")
    graph_app = None

# EDI-63: limite mensal de mensagens por tenant — checagem ANTES do invoke() (zero
# chamadas de LLM numa mensagem bloqueada) e notificação de marco DEPOIS.
_tenant_limit_config = PostgresTenantLimitConfig()
_usage_counter = PostgresUsageCounter()
check_tenant_limit_use_case = CheckTenantLimitUseCase(_tenant_limit_config, _usage_counter)

# EDI-139: assinatura do plano (teste grátis, pagamento em dia) — mesma regra de
# "antes de qualquer LLM" do limite mensal; tenants sem assinatura não são afetados.
check_subscription_access_use_case = CheckSubscriptionAccessUseCase(
    PostgresSubscriptionRepository(), PostgresConversationCounter()
)
notify_usage_milestones_use_case = NotifyUsageMilestonesUseCase(
    _tenant_limit_config,
    _usage_counter,
    PostgresNotificationClaim(),
    PostgresGlobalRecipients(),
    SmtpEmailSender(),
)

# EDI-53: histórico consultável — grava o turno (mensagem do cliente + resposta do
# atendente) em conversation_messages, em paralelo ao checkpoint do LangGraph.
record_conversation_turn_use_case = RecordConversationTurnUseCase(PostgresConversationMessageRepository())

# EDI-134: pausa quando um humano responde pelo celular, anti-loop entre IAs,
# opt-out e mensagens enviadas pelo número da empresa fora da IA.
conversation_guard_use_case = ConversationGuardUseCase(
    PostgresConversationSettingsRepository(),
    PostgresPausedContactRepository(),
    PostgresConversationMessageRepository(),
    EmailPauseNotifier(),
)
# Retomadas agendadas (grace da pausa humana): referência forte até terminarem.
_grace_tasks: set[asyncio.Task] = set()


def _invoke_graph(estado_inicial, configuracao_requisicao):
    # Limite global de execuções simultâneas do grafo (compartilhado com o chat do site).
    return invoke_graph_limited(graph_app, estado_inicial, configuracao_requisicao)


def _get_conversation_key(tenant_id: str, sender_phone: str, instance_name: str) -> str:
    return f"{tenant_id}:{sender_phone or instance_name}"


def _resolve_conversation(tenant_id: str, sender_phone: str, instance_name: str) -> Conversation:
    # CRÍTICO: o PostgresSaver indexa o checkpoint SOMENTE pelo thread_id, sem
    # considerar o tenant_id. Usar apenas o telefone como thread_id faz com que
    # o mesmo número, se falar com tenants diferentes (ou em instâncias distintas),
    # compartilhe o histórico persistido, vazando datas/agendamentos de outra
    # conversa para dentro da conversa atual. Por isso sempre prefixamos com o tenant_id.
    thread_id_sessao = sender_phone or instance_name or "default_session"
    thread_id_base = f"{tenant_id}:{thread_id_sessao}"
    # O numero de telefone e fixo pro cliente (nao muda como o localStorage do widget),
    # entao sem essa expiracao por inatividade a mesma thread ficaria ativa para sempre.
    return Conversation(
        tenant_id=tenant_id,
        phone=sender_phone,
        base_thread_id=thread_id_base,
        active_thread_id=resolve_active_thread_id(thread_id_base),
    )


def _to_graph_message(message: ConversationMessage) -> BaseMessage:
    if message.role == "human":
        return HumanMessage(content=message.content)
    return AIMessage(content=message.content)


def _to_graph_messages(messages: list[ConversationMessage]) -> list[BaseMessage]:
    """Mensagens retidas viram contexto do grafo; o pedido de confirmação de presença
    (D1) leva junto a marca de roteamento OPERATIONAL — ver graph_context.py."""
    return pending_to_graph_messages(messages)


def _get_conversation_lock(conversation_key: str) -> asyncio.Lock:
    lock = _conversation_locks.get(conversation_key)
    if lock is None:
        lock = asyncio.Lock()
        _conversation_locks[conversation_key] = lock
    return lock


async def manter_digitando_continuo(instance_name: str, sender_phone: str, stop_event: asyncio.Event):
    """
    Envia o evento de 'composing' a cada 3.0 segundos até que a flag stop_event seja ativada.
    """
    url = f"{EVOLUTION_API_URL}/chat/sendPresence/{instance_name}"
    
    # COMENTÁRIO DUMMY: Remove o sufixo '@s.whatsapp.net' se houver, pois a Evolution API 
    # exige apenas os dígitos numéricos no campo 'number'.
    numero_limpo = sender_phone.split("@")[0].strip() if sender_phone else ""
    
    payload = {
        "number": numero_limpo,
        "presence": "composing",
        "delay": 3500
    }
    
    # COMENTÁRIO: Aumenta o timeout do HTTP Client para 3.5s e ignora oscilações na resposta do digitando
    async with httpx.AsyncClient(timeout=60.0) as client:
        while not stop_event.is_set():
            try:
                await client.post(url, json=payload, headers=headers_global)
            except Exception:
                # Silencia erros de conectividade no status 'digitando' para não poluir o console
                pass
            
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                pass


class ReplyChannel(Protocol):
    """Canal por onde a resposta da IA volta ao cliente (EDI-133): responde sempre
    pelo mesmo canal por onde a mensagem chegou (Evolution/QR ou Meta oficial)."""

    async def keep_typing(self, sender_phone: str, stop_event: asyncio.Event) -> None:
        ...

    async def send_text(self, sender_phone: str, text: str) -> None:
        ...


class EvolutionReplyChannel:
    def __init__(self, instance_name: str):
        self.instance_name = instance_name

    async def keep_typing(self, sender_phone: str, stop_event: asyncio.Event) -> None:
        await manter_digitando_continuo(self.instance_name, sender_phone, stop_event)

    async def send_text(self, sender_phone: str, text: str) -> None:
        endpoint_send = f"{EVOLUTION_API_URL}/message/sendText/{self.instance_name}"
        numero_limpo = sender_phone.split("@")[0].strip() if sender_phone else ""
        payload_envio = {
            "number": numero_limpo,
            "text": text
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(endpoint_send, json=payload_envio, headers=headers_global)
            if response.status_code in [200, 201]:
                logger.info(f"[WhatsApp] Resposta enviada com sucesso para {sender_phone}")
            else:
                logger.error(f"[WhatsApp Error] Falha Evolution API ({response.status_code}): {response.text}")


async def buscar_instancia_por_nome(instance_name: str) -> dict | None:
    """
    Busca o tenant_id e dados da instância com base no instance_name recebido do Webhook.
    """
    query = """
        SELECT tenant_id, instance_name, phone_number 
        FROM whatsapp_instances
        WHERE instance_name = %s AND active = True
    """
    
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, (instance_name,))
            result = cur.fetchone() # COMENTÁRIO: fetchone traz a linha única diretamente
            
            if not result:
                return None
            
            columns = [desc[0] for desc in cur.description]
            return dict(zip(columns, result))


        
async def salvar_instancia_banco(tenant_id: str, instance_name: str) -> dict:
    """
    Insere ou atualiza o registro da instância vinculando-a ao tenant no banco.
    """
    query = """
        INSERT INTO whatsapp_instances (tenant_id, instance_name)
        VALUES (%s, %s)
        ON CONFLICT (instance_name) 
        DO UPDATE SET tenant_id = EXCLUDED.tenant_id, updated_at = CURRENT_TIMESTAMP
        RETURNING id, tenant_id, instance_name
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, (tenant_id, instance_name))
            result = cur.fetchone()
            columns = [desc[0] for desc in cur.description]
            return dict(zip(columns, result))
    

            
    
# COMENTÁRIO: Lógica de execução do Agente IA em Background
async def processar_mensagem_e_responder(
    tenant_id: str,
    sender_phone: str,
    user_message: str,
    instance_name: str,
    reply_channel: ReplyChannel | None = None,
    resume_after: datetime | None = None,
):
    """
    Executa o pipeline do LangGraph e cancela a animação de digitando imediatamente após a resposta.
    Sem `reply_channel`, responde pela instância Evolution (`instance_name`).
    Com `resume_after` (EDI-134), não há mensagem nova: a IA reassume a conversa
    respondendo as mensagens do lead retidas durante a pausa humana.
    """
    reply_channel = reply_channel or EvolutionReplyChannel(instance_name)
    conversation_key = _get_conversation_key(tenant_id, sender_phone, instance_name)
    conversation_lock = _get_conversation_lock(conversation_key)
    resposta_final = ""

    async with conversation_lock:
        conversation = await asyncio.to_thread(_resolve_conversation, tenant_id, sender_phone, instance_name)
        thread_id_base = conversation.base_thread_id
        thread_id_grafo = conversation.active_thread_id

        # EDI-63: checa o limite mensal ANTES de qualquer LLM (nem o "digitando..."
        # chega a aparecer) — uma mensagem bloqueada não gera nenhuma chamada de LLM
        # nem resposta ao cliente final.
        bloqueado_por_limite = await asyncio.to_thread(
            check_tenant_limit_use_case.execute, tenant_id, conversation_key
        ) or await asyncio.to_thread(check_subscription_access_use_case.execute, tenant_id, conversation_key)
        if bloqueado_por_limite:
            return

        # EDI-134: opt-out, pausa humana e anti-loop decidem antes de qualquer LLM.
        try:
            if resume_after is None:
                decision = await asyncio.to_thread(
                    conversation_guard_use_case.on_lead_message, conversation, user_message
                )
                if decision.action == ACTION_HOLD:
                    _agendar_retomada_apos_grace(
                        tenant_id, sender_phone, instance_name, reply_channel,
                        decision.received_at, decision.grace_minutes,
                    )
                    logger.info(f"[EDI-134] {sender_phone} em atendimento humano — IA aguardando (tenant {tenant_id})")
                    return
                if decision.action != ACTION_REPLY:
                    logger.info(f"[EDI-134] IA não responde {sender_phone} ({decision.reason}, tenant {tenant_id})")
                    return
            elif not await asyncio.to_thread(
                conversation_guard_use_case.should_resume_after_grace, conversation, resume_after
            ):
                return
            pendentes = await asyncio.to_thread(conversation_guard_use_case.claim_pending_context, conversation)
        except Exception as ex:
            # Falha no controle nunca derruba o atendimento: segue respondendo como antes.
            logger.error(f"[EDI-134] Falha no controle de conversa do tenant {tenant_id}: {ex}")
            if resume_after is not None:
                return
            pendentes = []

        if resume_after is not None:
            mensagens_do_lead = [m for m in pendentes if m.role == "human"]
            if not mensagens_do_lead:
                return
            user_message = mensagens_do_lead[-1].content

        now = asyncio.get_running_loop().time()
        last_finished_at = _conversation_last_finished_at.get(conversation_key)
        if last_finished_at is not None:
            elapsed = now - last_finished_at
            remaining = MESSAGE_PROCESSING_GAP_SECONDS - elapsed
            if remaining > 0:
                await asyncio.sleep(remaining)

        stop_typing_event = asyncio.Event()

        # Inicia o loop do digitando em background
        typing_task = asyncio.create_task(
            reply_channel.keep_typing(sender_phone, stop_typing_event)
        )

        try:
            logger.info(f"[WhatsApp] Processando mensagem do tenant {tenant_id} para {sender_phone}")
            
            # EDI-134: o que foi dito fora da IA (humano no celular, disparos externos,
            # mensagens retidas na pausa) entra no contexto antes da mensagem atual.
            mensagens_novas = _to_graph_messages(pendentes)
            if resume_after is None:
                mensagens_novas.append(HumanMessage(content=user_message))
            estado_inicial = {
                "messages": mensagens_novas
            }

            configuracao_requisicao = {
                "configurable": {
                    "tenant_id": tenant_id,
                    "thread_id": thread_id_grafo,
                    "base_thread_id": thread_id_base
                }
            }

            # COMENTÁRIO 1: Aumentado timeout para 60s para dar tempo da LLM + DB sem dar timeout
            async with asyncio.timeout(60.0):
                result = await asyncio.to_thread(
                    _invoke_graph, estado_inicial, configuracao_requisicao
                )

            # Se o Grafo executou com sucesso, extrai o texto da resposta
            if result and "messages" in result and result["messages"]:
                resposta_final = result["messages"][-1].content

                # EDI-53: registra o turno em conversation_messages (histórico
                # consultável) — nunca lança, mesmo padrão de isolamento do EDI-60.
                # Ao reassumir (EDI-134) as mensagens do lead já estão gravadas.
                if resume_after is None:
                    await asyncio.to_thread(
                        record_conversation_turn_use_case.execute,
                        tenant_id,
                        thread_id_base,
                        thread_id_grafo,
                        user_message,
                        resposta_final,
                    )
                else:
                    await asyncio.to_thread(conversation_guard_use_case.record_ai_reply, conversation, resposta_final)

            # EDI-63: avisos de 50/80/100% do limite mensal — nunca lança nem
            # atrasa perceptivelmente a resposta.
            await asyncio.to_thread(notify_usage_milestones_use_case.execute, tenant_id)

        except Exception as ex:
            logger.error(f"[WhatsApp-WebHook] Erro no grafo do tenant {tenant_id} para {sender_phone}: {str(ex)}")
            get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="whatsapp_webhook").error(
                message=f"WhatsApp message processing failed: {ex}",
                method="modules.webhook.whatsapp.processar_mensagem_e_responder",
                line=245,
                thread_id=thread_id_base,
                extra={"error": str(ex)},
            )
            # COMENTÁRIO 2: Define a mensagem de erro APENAS se o Grafo não tiver retornado nada antes
            if not resposta_final:
                resposta_final = "Desculpe, tive um problema ao processar sua solicitação. Pode tentar novamente em instantes?"

        finally:
            # COMENTÁRIO 3: Cancela a task do digitando IMEDIATAMENTE sem esperar o loop HTTP terminar
            stop_typing_event.set()
            typing_task.cancel()
            try:
                await typing_task
            except asyncio.CancelledError:
                pass

        # COMENTÁRIO 4: Dispara uma ÚNICA mensagem para o WhatsApp enquanto a conversa ainda está travada.
        if resposta_final:
            try:
                await reply_channel.send_text(sender_phone, resposta_final)
            except Exception as err_send:
                logger.error(f"[WhatsApp Error] Falha ao enviar resposta para o WhatsApp: {str(err_send)}")
                get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="whatsapp_webhook").error(
                    message=f"Failed to send WhatsApp reply: {err_send}",
                    method="modules.webhook.whatsapp.processar_mensagem_e_responder",
                    line=276,
                    thread_id=thread_id_base,
                    extra={"error": str(err_send)},
                )

        _conversation_last_finished_at[conversation_key] = asyncio.get_running_loop().time()


def _agendar_retomada_apos_grace(
    tenant_id: str,
    sender_phone: str,
    instance_name: str,
    reply_channel: ReplyChannel,
    received_at: datetime | None,
    grace_minutes: int,
) -> None:
    """EDI-134: se o humano não responder o lead em `grace_minutes`, a IA reassume."""
    if received_at is None:
        return

    async def _retomar() -> None:
        await asyncio.sleep(grace_minutes * 60)
        await processar_mensagem_e_responder(
            tenant_id, sender_phone, "", instance_name, reply_channel, resume_after=received_at
        )

    task = asyncio.create_task(_retomar())
    _grace_tasks.add(task)
    task.add_done_callback(_grace_tasks.discard)


async def registrar_mensagem_da_empresa(
    tenant_id: str,
    contact_phone: str,
    text: str,
    instance_name: str,
    device_source: str | None = None,
    origin: str | None = None,
) -> None:
    """EDI-134: mensagem enviada pelo número da empresa fora da IA (celular,
    Redrive, app WhatsApp Business). Humano → pausa a IA no contato; externo →
    vira contexto se o tenant ativou `save_external_messages`. Nunca responde."""
    try:
        conversation = await asyncio.to_thread(_resolve_conversation, tenant_id, contact_phone, instance_name)
        classified = await asyncio.to_thread(
            conversation_guard_use_case.on_business_message, conversation, text, device_source, origin
        )
        logger.info(f"[EDI-134] Mensagem da empresa para {contact_phone} classificada como {classified} (tenant {tenant_id})")
    except Exception as ex:
        logger.error(f"[EDI-134] Falha ao registrar mensagem da empresa (tenant {tenant_id}): {ex}")
