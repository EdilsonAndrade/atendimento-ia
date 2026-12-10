# app/api/v1/endpoints/chat.py
import asyncio
import logging
import os
import jwt
from fastapi import APIRouter, Request, status, HTTPException, Header, Depends
from langchain_core.messages import HumanMessage
from app.schemas.chat import MessageRequest, ChatResponse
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
logger = logging.getLogger(__name__)
router = APIRouter()
from modules.token.token_verify import verificar_token
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from modules.tenant.tenant_service import TenantService
from app.core.limiter import limiter
from modules.observability.interface.logger_factory import get_logger
SECRET_KEY = os.getenv("SECRET_KEY", "mudar_senha_123")
ALGORITHM = os.getenv("ALGORITHM", "HS256")


MESSAGE_PROCESSING_GAP_SECONDS = float(os.getenv("CHAT_MESSAGE_GAP_SECONDS", "5.0"))
_chat_locks: dict[str, asyncio.Lock] = {}
_chat_last_finished_at: dict[str, float] = {}





# Instanciamos o grafo compilado com o PostgresSaver UMA ÚNICA VEZ (Singleton)
# Isso mantém a conexão/checkpointer ativos para recuperar o histórico entre requisições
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



def _invoke_graph(graph_app, estado_inicial, configuracao_requisicao):
    # Limite global de execuções simultâneas do grafo (compartilhado com o WhatsApp).
    return invoke_graph_limited(graph_app, estado_inicial, configuracao_requisicao)

CHAT_PROCESSING_TIMEOUT_SECONDS = float(os.getenv("CHAT_PROCESSING_TIMEOUT_SECONDS", "40"))


async def _processar_mensagem_com_lock(conversation_lock, conversation_key, estado_inicial, configuracao_requisicao):
    """Executa o grafo para UMA mensagem segurando o lock da conversa até o grafo
    terminar de verdade.

    Antes, o `asyncio.timeout(40)` liberava o lock assim que o cliente recebia o 504,
    mas a thread do grafo (LLM + Google Calendar + checkpoint) continuava rodando. Se o
    cliente reenviava a mensagem ("tente novamente"), a nova execução rodava em paralelo
    com a antiga sobre o MESMO checkpoint: o agendamento da execução antiga era criado
    sem o cliente saber e a nova via o próprio horário "ocupado" (ou duplicava a
    reserva). Agora, no timeout, o 504 sai na hora, mas o lock só é solto quando a
    execução órfã termina — a próxima mensagem espera e já enxerga o resultado dela.
    """
    loop = asyncio.get_running_loop()
    await conversation_lock.acquire()
    lock_entregue_a_tarefa = False
    try:
        last_finished_at = _chat_last_finished_at.get(conversation_key)
        if last_finished_at is not None:
            remaining = MESSAGE_PROCESSING_GAP_SECONDS - (loop.time() - last_finished_at)
            if remaining > 0:
                await asyncio.sleep(remaining)

        # O invoke é bloqueante (LLM + Postgres), então roda em uma thread separada
        # para não travar o event loop enquanto atende outras requisições.
        tarefa = asyncio.ensure_future(
            asyncio.to_thread(_invoke_graph, graph_app, estado_inicial, configuracao_requisicao)
        )
        try:
            result = await asyncio.wait_for(asyncio.shield(tarefa), timeout=CHAT_PROCESSING_TIMEOUT_SECONDS)
        except (TimeoutError, asyncio.TimeoutError, asyncio.CancelledError) as interrupcao:
            # Timeout OU cliente desconectou no meio (CancelledError): nos dois casos a
            # thread do grafo segue rodando, então o lock fica com ela.
            def _liberar_quando_terminar(t: asyncio.Future):
                _chat_last_finished_at[conversation_key] = loop.time()
                conversation_lock.release()
                if not t.cancelled() and t.exception() is not None:
                    logger.error(
                        f"❌ [TIMEOUT] Execução órfã da conversa {conversation_key} falhou: {t.exception()}"
                    )
                else:
                    logger.warning(f"[TIMEOUT] Execução órfã da conversa {conversation_key} concluída após o 504.")

            tarefa.add_done_callback(_liberar_quando_terminar)
            lock_entregue_a_tarefa = True
            if isinstance(interrupcao, asyncio.CancelledError):
                raise
            raise TimeoutError()

        _chat_last_finished_at[conversation_key] = loop.time()
        return result["messages"][-1].content
    finally:
        if not lock_entregue_a_tarefa:
            conversation_lock.release()


@router.post("/chat", response_model=ChatResponse, status_code=status.HTTP_200_OK, summary="Interagir com o Agente de IA")
@limiter.limit("10/minute")
async def chat_interaction(
    request: Request,
    payload: MessageRequest,
    tenant_id: str = Depends(verificar_token),
):
    """
    Dispara um fluxo de conversa dentro do Grafo de Estados (LangGraph).
    O roteamento de intenção e a conexão com os arquivos vetoriais do cliente
    são estabelecidos dinamicamente a partir do ID do tenant, que pode vir
    por header (WhatsApp/integrações) ou pelo próprio corpo da requisição
    quando a origem é uma plataforma como o site.
    A memória é persistida no PostgreSQL por meio do PostgresSaver.
    """
    tenant_id = tenant_id or payload.tenant_id

    if not tenant_id or not str(tenant_id).strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="É obrigatório informar o tenant. Envie o cabeçalho X-Tenant-ID ou o campo tenant_id no corpo da requisição."
        )

    estado_inicial = {
        "messages": [HumanMessage(content=payload.message)],
        "current_date": "",
        "selected_slot": "",
        "alternatives_suggested": []
    }
    
    # Enviamos o tenant_id (para o RAG) e o thread_id (para o PostgresSaver)
    # CRÍTICO: o PostgresSaver do LangGraph indexa o checkpoint SOMENTE pelo thread_id.
    # Se dois tenants (ou dois visitantes sem thread_id próprio) usarem o mesmo valor,
    # eles passam a compartilhar o MESMO histórico de mensagens persistido, misturando
    # datas e agendamentos de conversas antigas/de outros clientes na conversa atual.
    # Por isso o thread_id enviado ao grafo é SEMPRE prefixado com o tenant_id.
    thread_id_sessao = payload.thread_id or "default_session"
    thread_id_base = f"{tenant_id}:{thread_id_sessao}"
    # O thread_id do widget fica salvo no localStorage do cliente e pode ser reaproveitado
    # por dias/semanas. Resolvemos aqui, no backend, se essa conversa esta "parada" ha muito
    # tempo (CHAT_SESSION_IDLE_MINUTES) e, se sim, geramos uma nova sessao automaticamente -
    # sem depender do front avisar o cliente pra abrir uma conversa nova.
    thread_id_grafo = resolve_active_thread_id(thread_id_base)
    conversation_key = thread_id_grafo
    conversation_lock = _chat_locks.setdefault(conversation_key, asyncio.Lock())
    
    configuracao_requisicao = {
        "configurable": {
            "tenant_id": tenant_id,
            "thread_id": thread_id_grafo,
            "base_thread_id": thread_id_base
        }
    }

    # EDI-63: checa o limite mensal ANTES de invocar o grafo — uma mensagem
    # bloqueada não gera nenhuma chamada de LLM nem resposta ao cliente final.
    bloqueado_por_limite = await asyncio.to_thread(
        check_tenant_limit_use_case.execute, tenant_id, thread_id_grafo
    ) or await asyncio.to_thread(check_subscription_access_use_case.execute, tenant_id, thread_id_grafo)
    if bloqueado_por_limite:
        return ChatResponse(tenant_id=tenant_id, status="success", response="")

    try:
        # O lock é por conversa e não por tenant: clientes diferentes do mesmo tenant
        # podem processar mensagens em paralelo sem bloquear um ao outro.
        resposta_final = await _processar_mensagem_com_lock(
            conversation_lock, conversation_key, estado_inicial, configuracao_requisicao
        )

        # EDI-53: registra o turno em conversation_messages (histórico consultável) —
        # nunca lança, mesmo padrão de isolamento de falha do EDI-60.
        await asyncio.to_thread(
            record_conversation_turn_use_case.execute,
            tenant_id,
            thread_id_base,
            thread_id_grafo,
            payload.message,
            resposta_final,
        )

        # EDI-63: avisos de 50/80/100% do limite mensal — depois do invoke bem
        # sucedido, nunca bloqueia nem atrasa perceptivelmente a resposta (a
        # própria use case nunca lança).
        logger.info(f"[EDI-63] Disparando notificação de uso para tenant_id={tenant_id}")
        await asyncio.to_thread(notify_usage_milestones_use_case.execute, tenant_id)
        logger.info(f"[EDI-63] Notificação completada para tenant_id={tenant_id}")

        return ChatResponse(
            tenant_id=tenant_id,
            status="success",
            response=resposta_final
        )
    except TimeoutError:
        logger.error(
            f"❌ [TIMEOUT] O processamento da mensagem estourou o tempo limite para a thread {payload.thread_id}"
        )
        get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="chat_api").error(
            message=f"Chat request timed out ({CHAT_PROCESSING_TIMEOUT_SECONDS:.0f}s)",
            method="app.api.v1.endpoints.chat.chat_interaction",
            line=186,
            thread_id=thread_id_grafo,
            extra={"error": "TIMEOUT"},
        )
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="O serviço de atendimento demorou muito para responder. Por favor, tente novamente.",
        )
    except Exception as ex:
        # Log detalhado do erro no servidor para monitoramento interno
        logger.error(
            f"❌ [AGENT ERROR] Falha inesperada no processamento da thread {payload.thread_id}: {str(ex)}",
            exc_info=True,
        )
        get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="chat_api").error(
            message=f"Chat request failed: {ex}",
            method="app.api.v1.endpoints.chat.chat_interaction",
            line=194,
            thread_id=thread_id_grafo,
            extra={"error": str(ex)},
        )

        # Retorno amigável em JSON sem expor stack traces sensíveis de banco/código para o cliente
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Ocorreu um erro interno ao processar sua solicitação no Atendimento de IA. Nossa equipe já foi notificada.",
        )

   
        
@router.get("/chat/init")
@limiter.limit("5/minute")
def inicializar_widget(request: Request, tenant_id: str | None = Header(default=None, alias="X-Tenant-ID")):
    """
    O frontend chama esta rota passando o tenant_id aberto na URL UMA ÚNICA VEZ.
    O backend devolve um token assinado e temporário.
    """
    tenant_service = TenantService()
    if not tenant_id or not str(tenant_id).strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso negado."
        )
    
    tenant_config = tenant_service.get_tenant_by_id(tenant_id)
        
    origin = request.headers.get("origin", "") or request.headers.get("referer", "") or ""
    
    netloc_bruto = urlparse(origin).netloc.lower()
    domain_origen = netloc_bruto.split(":")[0] if netloc_bruto else ""
    
    if not tenant_config:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso negado."
        )
        
    authorized_domains = [d.lower() for d in tenant_config.get("allowed_domains", [])]
    if not tenant_config or domain_origen not in authorized_domains:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso negado."
        )
    
    # Define que o token vai expirar em exatos 30 minutos a partir de agora
    tempo_expiracao = datetime.now(timezone.utc) + timedelta(minutes=30)
    
    
    # O "payload" é o pacote de dados que vai viajar dentro do token escondido
    payload = {
        "tenant_id": tenant_id, # Guarda de qual empresa é este chat
        "exp": tempo_expiracao  # Regra obrigatória do JWT para data de vencimento
    }
    
    # Gera o token em formato de texto gigante e criptografado
    token_assinado = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)
    
    # Devolve para o frontend salvar na memória (ex: sessionStorage)
    return {
        "access_token": token_assinado,
        "token_type": "bearer"
    }