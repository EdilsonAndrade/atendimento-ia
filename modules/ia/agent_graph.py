# modules/ia/agent_graph.py
import psycopg
import os
import re
import threading
from psycopg_pool import ConnectionPool
from typing import TypedDict, Annotated, Sequence, Literal, Optional
from pydantic import BaseModel, Field
from langchain_openai import ChatOpenAI
from langchain_core.messages import BaseMessage, AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig  # IMPORTANTE: Para receber as configs dinâmicas do FastAPI
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.postgres import PostgresSaver
from modules.agendamento.booking_tools import confirmar_agendamento
from modules.agendamento.agenda_tool import consultar_horarios_disponiveis
from modules.agendamento.delete_agenda_tool import cancelar_agendamento
from modules.agendamento.consulta_agenda_tool import consulta_agendamento
from infrastructure.connection import DB_URI
from prompts.load_prompt import (
    carregar_operacional_prompt,
    carregar_institutional_prompt,
    carregar_chitchat_prompt,
)
from prompts.system_prompt_loader import (
    carregar_groundedness_rule,
    carregar_chitchat_no_knowledge_rule,
    carregar_booking_integrity_rule,
    carregar_booking_invite_rule,
    carregar_no_deferred_reply_rule,
    carregar_past_booking_rule,
    carregar_presence_confirmation_rule,
    carregar_routing_agent_prompt,
    carregar_waitlist_rule,
)
from modules.agendamento.tools.google_calendario.agenda_tool import build_agendar_tool
from modules.agendamento.tools.google_calendario.consulta_agenda_tool import build_consulta_tool
from modules.agendamento.tools.google_calendario.delete_agenda_tool import build_delete_tool
from modules.agendamento.tools.google_calendario.presenca_tool import build_presenca_tool
from modules.agendamento.tools.google_calendario.waitlist_tool import build_waitlist_tools
from modules.google_calendar.google_calendar_service import GoogleCalendarService
from modules.tenant.tenant_service import TenantService
from util.ai_helpers import sanitize_for_openai_strict_format  # COMENTÁRIO: Importa a função de higienização de histórico
from modules.ia.thread_session import get_latest_session_summary, build_session_summary_context_block
from modules.token_usage.application.record_token_usage import RecordTokenUsageUseCase
from modules.token_usage.infrastructure.postgres_token_usage_repository import PostgresTokenUsageRepository
from modules.token_usage.infrastructure.redis_retry_queue import RedisStreamRetryQueue
from langchain_core.messages import trim_messages
from util.ai_helpers import (
    extract_customer_profile,
    build_customer_context_block,
)
from util.time_helpers import get_tabela_dias
from util.prompt_logger import log_llm_prompt
from modules.observability.interface.logger_factory import get_logger


# Janela da tabela CALENDAR REFERENCE enviada ao LLM. Com só 7 dias o modelo tinha que
# calcular sozinho qualquer data além da semana corrente ("dia 30", "semana que vem",
# "quinta da outra semana") e errava o dia da semana/data. get_tabela_dias devolve uma
# LISTA; antes ela era injetada direto no prompt e virava o repr do Python
# ("['• Hoje ...', '• Amanhã ...']"). Aqui vira uma linha por dia.
DIAS_TABELA_CALENDARIO = int(os.getenv("CALENDAR_REFERENCE_DAYS", "21"))


def _tabela_calendario():
    """Primeiros 7 dias com rótulo relativo (hoje, amanhã, quinta-feira...) — o que
    "quinta-feira" sozinha significa — e, depois, as datas seguintes como "Daqui a N dias", para o modelo não confundir a
    quinta desta semana com a da próxima."""
    tabela_dias, hora_atual_str, data_hoje_iso = get_tabela_dias(max(DIAS_TABELA_CALENDARIO, 7))
    linhas = list(tabela_dias[:7])
    for indice, linha in enumerate(tabela_dias[7:], start=7):
        # linha original: "• Quinta-feira (quinta-feira): 26/11/2026 (ISO: '2026-11-26')"
        resto = linha.split(" (", 1)[1] if " (" in linha else linha
        linhas.append(f"• Daqui a {indice} dias ({resto}")
    # A nota vai DENTRO do texto da tabela porque o template do prompt vem do banco (por
    # tenant) e só garante o placeholder {tabela_calendario_str}. Sem ela o modelo tratava
    # a tabela como limite de agenda e respondia "só consigo verificar os próximos 7 dias"
    # para qualquer data além dela (bug reproduzido no chat do site em 16/11/2026).
    linhas.append(
        "• Datas além desta tabela também são válidas para consulta e agendamento: "
        "a tabela é só referência para resolver termos relativos. Nunca recuse uma data "
        "futura por estar fora dela — calcule a data ISO e consulte a agenda normalmente."
    )
    return "\n".join(linhas), hora_atual_str, data_hoje_iso
# ============================================================================
# ALTERAÇÃO DE IMPORT: Substitui o VectorManager antigo pelo GerenciadorVetores
# ============================================================================
# REMOVIDO: from modules.vetorizacao.vector_manager import VectorManager
from modules.vetorizacao.gerenciador_vetores import GerenciadorVetores  # COMENTÁRIO: Utiliza a classe do PGVector
llm_model = os.getenv("LLM", "llama3.3")
api_key = os.getenv("API_KEY")
print(f"Acessando o banco {DB_URI}")

# GROUNDEDNESS_RULE, CHITCHAT_NO_KNOWLEDGE_RULE e BOOKING_INTEGRITY_RULE eram
# constantes hardcoded aqui. Desde o EDI-71 são administráveis pelo Painel Admin
# (tabela `system_prompts`, endpoints `/api/v1/system-prompts`) e carregadas via
# `prompts.system_prompt_loader`, que mantém o mesmo texto hardcoded como
# fallback local caso o banco esteja indisponível — ver esse módulo para o
# conteúdo e o contexto histórico de cada regra.

# --- Guardrails de SAÍDA do operational_node (pós-invocação do LLM) ---------
# Duas falhas reais já observadas em produção, ambas com a mesma causa raiz
# (o modelo narra/completa uma ação de agenda em texto em vez de USAR o canal
# nativo de tool calling — mais comum quando o "thinking" está desabilitado):
#
# 1. TOOL_CALL_MARKUP_LEAK_PATTERN: o modelo serializa a chamada de ferramenta
#    como texto solto no `content` (ex.: tokens especiais do DeepSeek tipo
#    "<｜tool▁calls▁begin｜>", "invoke name=..."), então resposta_ia.tool_calls
#    fica vazio e o grafo termina o turno mandando esse lixo pro WhatsApp.
# 2. BOOKING_CONFIRMATION_CLAIM_PATTERN: o modelo afirma em texto que
#    consultou/confirmou/reservou um horário sem nenhuma ToolMessage real no
#    turno — cliente sai achando que tem agendamento que nunca foi criado.
TOOL_CALL_MARKUP_LEAK_PATTERN = re.compile(
    r"DSML|<\｜?\|?tool[_▁]calls|<\|?tool_calls|invoke\s+name=|<function_calls>",
    re.IGNORECASE,
)
#
# EDI-72: o padrão original exigia "agendamento" IMEDIATAMENTE seguido de
# "confirmad", então "Seu agendamento FOI confirmado com sucesso!" (frase real
# vista em produção) não batia com nada aqui e passou reto sem lastro de tool.
# Regex nunca cobre 100% da paráfrase em PT-BR livre — ver calendar_judge_agent
# abaixo para a defesa que não depende só deste padrão.
BOOKING_CONFIRMATION_CLAIM_PATTERN = re.compile(
    r"est[aá]\s+reservad|agendamento\s+(foi\s+)?confirmad|confirmad[oa]?\s+com\s+sucesso|"
    r"reservad[oa]?\s+com\s+sucesso|hor[aá]rio\s+(est[aá]\s+)?confirmad|"
    r"foi\s+agendad|est[aá]\s+marcad|temos\s+disponibilidade|hor[aá]rio\s+(est[aá]\s+)?livre|"
    r"consultando\s+a\s+agenda|verificando\s+a\s+(agenda|disponibilidade)|"
    r"cancelamento\s+(foi\s+)?confirmad|foi\s+cancelad[oa]?\s+com\s+sucesso|"
    r"reagendamento\s+(foi\s+)?confirmad|foi\s+reagendad",
    re.IGNORECASE,
)


# Intenção explícita de agenda NA MENSAGEM DO CLIENTE. Diferente do atalho antigo
# (removido) que olhava a mensagem da PRÓPRIA IA, aqui só o verbo do cliente conta.
# Motivo: o routing_agent herda o contexto da conversa e, depois de uma pergunta de
# preço/produto, classificava "e consigo agendar uma demo com vocês?" como INSTITUTIONAL.
# O institutional_node não tem tools de agenda, então respondia "me passa seus dados que
# a equipe entra em contato" em vez de agendar (reproduzido no chat do site em 16/11/2026).
# O operational_node também recebe o contexto do RAG, então uma dúvida institucional
# que caia aqui continua sendo respondida.
BOOKING_INTENT_PATTERN = re.compile(
    r"\b(agend\w*|reagend\w*|marc(ar|amos|ad[oa]s?)\b|remarc\w*|desmarc\w*|"
    r"cancel(ar|a|o|amento|led)?\b|hor[aá]rios?\s+(livre|dispon[ií]ve)\w*|"
    r"book(ing)?\b|schedul\w*|reschedul\w*|appointment)",
    re.IGNORECASE,
)


def _cliente_pediu_acao_de_agenda(messages) -> bool:
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            conteudo = m.content if isinstance(m.content, str) else str(m.content)
            return bool(BOOKING_INTENT_PATTERN.search(conteudo))
    return False


def _resposta_sem_lastro_de_tool(resposta_ia, mensagens_chat) -> str | None:
    """
    Detecta as duas falhas descritas acima numa resposta SEM tool_calls reais.
    Retorna o nome do guardrail acionado ("markup_leak" ou "unfounded_claim"),
    ou None se a resposta estiver ok. Uma resposta com tool_calls válidos nunca
    aciona isso (ela ainda vai passar pelo tools_condition normalmente).
    """
    if getattr(resposta_ia, "tool_calls", None):
        return None

    conteudo = resposta_ia.content if isinstance(resposta_ia.content, str) else ""
    if not conteudo:
        return None

    if TOOL_CALL_MARKUP_LEAK_PATTERN.search(conteudo):
        return "markup_leak"

    if BOOKING_CONFIRMATION_CLAIM_PATTERN.search(conteudo):
        # Só é violação se não houve NENHUM resultado de tool desde a última
        # pergunta do usuário — anda pra trás e para no primeiro Human ou Tool.
        for m in reversed(mensagens_chat):
            if isinstance(m, ToolMessage):
                return None
            if isinstance(m, HumanMessage):
                break
        return "unfounded_claim"

    return None

# Instâncias globais dos serviços de infraestrutura.
# Envolvidas em try/except (mesmo padrão do graph_app em chat.py) para que a
# indisponibilidade de infra externa (Postgres, credentials.json) não impeça
# o módulo de ser importado — o erro real só aparece quando o serviço é usado.
try:
    tenant_service = TenantService()
except Exception as e:
    print(f"⚠️ Alerta: Erro ao inicializar TenantService: {e}")
    tenant_service = None

try:
    calendar_service = GoogleCalendarService(service_account_path="credentials.json")
except Exception as e:
    print(f"⚠️ Alerta: Erro ao inicializar GoogleCalendarService: {e}")
    calendar_service = None

print("🚀 [GLOBAL] Inicializando Gerenciador de Vetores e Modelo HuggingFace...")
# O modelo sobe para a RAM APENAS UMA VEZ ao ligar o container!
try:
    vector_manager_global = GerenciadorVetores()
except Exception as e:
    print(f"⚠️ Alerta: Erro ao inicializar GerenciadorVetores: {e}")
    vector_manager_global = None
# ============================================================================
# PASSO 1: ESTRUTURA DO ESTADO (O "Quadro Negro" Compartilhado)
# ============================================================================
class AgentState(TypedDict):
    # 'messages' vai guardar todo o histórico da conversa (perguntas e respostas).
    # O 'add_messages' avisa o LangGraph que, toda vez que uma nova mensagem chegar,
    # ela deve ser adicionada no fim da lista (append), em vez de apagar as antigas.
    messages: Annotated[Sequence[BaseMessage], add_messages]
    
    # Aqui guardamos metadados de controle do nosso fluxo de agendamento
    current_date: str          # Guarda a data que o usuário quer (ex: "2026-07-10")
    selected_slot: str         # Guarda o horário escolhido (ex: "10:00")
    alternatives_suggested: list  # Lista de horários alternativos que oferecemos a ele

    # EDI-72: controle do calendar_judge_agent (ver definição abaixo). Ambos são
    # sempre reescritos pelo próprio nó a cada execução — não há reducer custom,
    # o valor retornado pelo nó simplesmente substitui o anterior no state.
    judge_redirect_count: int  # Quantas vezes o juiz já redirecionou para operational_node neste turno
    judge_verdict: str         # "confirmed" | "redirect" | "blocked" — última decisão do juiz
    


# ============================================================================
# PASSO 2: CRIAÇÃO DO PRIMEIRO NÓ (O Agente Roteador)
# ============================================================================

# Inicializamos o modelo local Llama 3 (temperature=0 para decisões lógicas)
# NOTA (thinking desabilitado): em algum momento anterior o "thinking" foi desligado
# de propósito porque o modelo estava contando piadas fora de contexto no chitchat_node.
# Testando agora com thinking HABILITADO (DeepSeek V4 Pro + CHITCHAT_NO_KNOWLEDGE_RULE já
# reforçada) — é o passo de deliberação que faltava para o modelo decidir chamar a tool em
# vez de narrar/alucinar o resultado em texto. Se o comportamento de piada fora de contexto
# voltar, descomentar o bloco "thinking" abaixo para religar o modo antigo.
# Envolvido em try/except (mesmo padrão do tenant_service/calendar_service/vector_manager_global
# acima) para que a ausência de API_KEY no ambiente (ex.: coleta de testes fora de container,
# onde o .env não é carregado — ver tests/conftest.py) não impeça o módulo de ser importado.
# O erro real só aparece quando o LLM é efetivamente invocado.
try:
    llm = ChatOpenAI(
        model=llm_model,
        api_key=api_key,
        base_url="https://api.deepseek.com/v1", # Garanta que a base URL aponta para a API do DeepSeek
        temperature=0,
        extra_body={
            "thinking": {
                 "type": "disabled"
            }
        }
    )
except Exception as e:
    print(f"⚠️ Alerta: Erro ao inicializar LLM (ChatOpenAI): {e}")
    llm = None

static_tools = [
    consultar_horarios_disponiveis, 
    confirmar_agendamento, 
    cancelar_agendamento, 
    consulta_agendamento
]
def get_tenant_tools(
    tenant_id: str,
    tenant_service,
    calendar_service,
    thread_id: str = "unknown",
    customer_profile: Optional[dict] = None,
    base_thread_id: Optional[str] = None,
):
    # D1: registro local dos agendamentos (base da confirmação de presença).
    booking_lifecycle = _booking_lifecycle()
    tools = [
        build_agendar_tool(
            tenant_id, tenant_service, calendar_service, thread_id,
            customer_profile=customer_profile, base_thread_id=base_thread_id,
            booking_lifecycle=booking_lifecycle,
        ),
        build_consulta_tool(
            tenant_id, tenant_service, calendar_service, thread_id,
            customer_profile=customer_profile, base_thread_id=base_thread_id,
        ),
        build_delete_tool(
            tenant_id, tenant_service, calendar_service, thread_id,
            customer_profile=customer_profile, base_thread_id=base_thread_id,
            booking_lifecycle=booking_lifecycle,
        ),
    ]
    # D1: com a confirmação de presença ligada, o agente pode registrar o "sim" do cliente.
    presence = _presence_settings(tenant_id)
    if presence is not None and presence.enabled and booking_lifecycle is not None:
        tools.append(
            build_presenca_tool(
                tenant_id, booking_lifecycle,
                customer_profile=customer_profile, base_thread_id=base_thread_id,
                timezone_name=presence.timezone,
            )
        )
    # D2: fila de espera e encaixe automático (só com o tenant ligado).
    waitlist = _waitlist_use_case(tenant_id, booking_lifecycle)
    if waitlist is not None:
        tools.extend(
            build_waitlist_tools(
                tenant_id, waitlist,
                customer_profile=customer_profile, base_thread_id=base_thread_id,
                timezone_name=presence.timezone if presence is not None else "America/Sao_Paulo",
            )
        )
    return tools


def _waitlist_use_case(tenant_id: str, booking_lifecycle):
    """Caso de uso da fila (D2) se o tenant ligou; senão None. Falha de banco = desligada."""
    if booking_lifecycle is None:
        return None
    try:
        from modules.waitlist.composition import build_waitlist_use_case, waitlist_enabled

        return build_waitlist_use_case() if waitlist_enabled(tenant_id) else None
    except Exception as e:
        print(f" -> [WAITLIST_FAIL] tenant_id={tenant_id} erro={e}")
        return None


def _booking_lifecycle():
    try:
        from modules.presence_confirmation.composition import build_lifecycle_use_case

        return build_lifecycle_use_case()
    except Exception as e:
        print(f" -> [BOOKING_LIFECYCLE_FAIL] erro={e}")
        return None


def _released_booking_block(tenant_id: str, base_thread_id: Optional[str]) -> str:
    """EDI-141: o horário do contato foi liberado por falta de confirmação. Falha de banco = sem bloco."""
    try:
        from modules.presence_confirmation.composition import build_released_booking_block

        block = build_released_booking_block(tenant_id, base_thread_id)
        return f"\n\n{block}" if block else ""
    except Exception as e:
        print(f" -> [RELEASED_BOOKING_FAIL] tenant_id={tenant_id} erro={e}")
        return ""


def _presence_settings(tenant_id: str):
    """Configuração da confirmação de presença (D1). Falha de banco = desligada."""
    try:
        from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
            PostgresPresenceSettingsRepository,
        )

        return PostgresPresenceSettingsRepository().get(tenant_id)
    except Exception as e:
        print(f" -> [PRESENCE_SETTINGS_FAIL] tenant_id={tenant_id} erro={e}")
        return None

def get_active_tools(
    tenant_id: str,
    thread_id: str = "unknown",
    customer_profile: Optional[dict] = None,
    base_thread_id: Optional[str] = None,
):
    """Resolve as tools de agendamento do tenant a partir de uma capacidade
    explícita (`scheduling_enabled`), não de um efeito colateral.

    Antes, a ausência de `google_calendar_id` caía em `static_tools` — ou seja,
    todo tenant recebia tools de agendamento por padrão, mesmo quem não tem
    negócio de agendamento nenhum (ex: um tenant institucional puro). Isso é o
    mesmo fail-open que o EDI-43 eliminou na resolução de prompt, só que em
    tools. Agora quem decide é o campo do tenant: sem agendamento habilitado,
    nenhuma tool de agendamento é oferecida ao modelo, ponto.
    """
    tenant = tenant_service.get_tenant_by_id(tenant_id)
    scheduling_enabled = bool(tenant.get("scheduling_enabled", True)) if tenant else True
    google_calendar_id = tenant.get("google_calendar_id") if tenant else None

    if not scheduling_enabled:
        active_tools = []
        backend = "scheduling_disabled"
    elif google_calendar_id:
        active_tools = get_tenant_tools(
            tenant_id, tenant_service, calendar_service, thread_id,
            customer_profile=customer_profile, base_thread_id=base_thread_id,
        )
        backend = "google_calendar"
    else:
        active_tools = static_tools
        backend = "internal_fallback"

    print(
        f" -> [TOOL CONFIG] tenant_id={tenant_id} backend={backend} "
        f"scheduling_enabled={scheduling_enabled} google_calendar_id={google_calendar_id!r} "
        f"tools={[tool.name for tool in active_tools]}"
    )
    return active_tools
    
def _intencao_anterior_nao_chitchat(messages) -> str | None:
    """
    Varre o histórico de trás pra frente procurando a última decisão do próprio
    routing_agent (persistida como AIMessage "Routing decision: X") que não seja
    CHITCHAT. Usado para: (1) dar contexto de continuação ao roteador quando a
    última mensagem do usuário é um reparo conversacional sem tópico próprio
    ("não entendi", "?", "como assim"); (2) servir de fallback quando o LLM
    devolve uma resposta que não bate com nenhuma das 3 classes esperadas —
    nesse caso NUNCA cair em CHITCHAT por default, que é o único nó sem RAG e
    sem tools (o pior destino possível para uma mensagem ambígua).
    """
    for m in reversed(messages):
        if isinstance(m, AIMessage) and str(m.content).startswith("Routing decision:"):
            decisao_anterior = str(m.content).replace("Routing decision:", "").strip()
            if decisao_anterior in ("OPERATIONAL", "INSTITUTIONAL"):
                return decisao_anterior
    return None


# ============================================================================
# RASTREAMENTO DE CUSTO DE TOKEN POR CHAMADA AO LLM (EDI-60)
# ============================================================================
# EDI-63: se o INSERT direto em chat_token_usage falhar, o registro vai para uma
# fila de retry (Redis Streams) em vez de só ser perdido — ver
# modules/token_usage/infrastructure/redis_retry_queue.py e retry_worker.py.
# A conexão Redis é lazy (redis-py só conecta na primeira chamada), então não há
# custo/risco de indisponibilidade aqui na inicialização do módulo.
try:
    _token_usage_retry_queue = RedisStreamRetryQueue()
except Exception as e:
    print(f"⚠️ Alerta: Erro ao inicializar RedisStreamRetryQueue: {e}")
    _token_usage_retry_queue = None

_token_usage_use_case = RecordTokenUsageUseCase(
    PostgresTokenUsageRepository(), retry_queue=_token_usage_retry_queue
)


def record_llm_usage(response, config: RunnableConfig, node_type: str) -> None:
    """Registra o custo/consumo de token de UMA chamada real ao LLM. Nunca lança
    exceção nem afeta a resposta ao cliente (FR-006) — a proteção vive dentro do
    próprio RecordTokenUsageUseCase."""
    configurable = config.get("configurable", {})
    _token_usage_use_case.execute(
        response=response,
        tenant_id=configurable.get("tenant_id", "default_tenant"),
        base_thread_id=configurable.get("base_thread_id"),
        thread_id=configurable.get("thread_id"),
        node_type=node_type,
    )


# ============================================================================
# PASSO 3: NÓ ROTEADOR COM GUARDRAIL DE CONTEXTO DUAL (routing_agent)
# ============================================================================
def routing_agent(state: AgentState, config: RunnableConfig):
    """
    Classifica a intenção combinando Guardrail de estado (respostas a perguntas anteriores)
    e envio de histórico nativo para o LLM.
    """
    print("\n --- [NÓ: routing_agent] LLM analisando a intenção do usuário... ---")

    configurable = config.get("configurable", {})
    tenant_id = configurable.get("tenant_id", "default_tenant")
    thread_id = configurable.get("thread_id", "unknown")

    # A classificação de intenção é decidida inteiramente pelo LLM abaixo — foi
    # removido o atalho por palavra-chave que forçava OPERATIONAL sempre que a
    # ÚLTIMA MENSAGEM DA PRÓPRIA IA continha palavras como "horário" ou "serviço",
    # mesmo fora de contexto de agendamento (ex: "informações sobre nossos
    # serviços, planos ou agendamentos" fazia qualquer resposta do cliente cair
    # em operational_node, inclusive perguntas institucionais).
    # Última decisão não-CHITCHAT do próprio roteador, usada como contexto de
    # continuação (ver _intencao_anterior_nao_chitchat) e como fallback seguro.
    intencao_anterior = _intencao_anterior_nao_chitchat(state["messages"])

    # Aciona o LLM passando as mensagens nativas. O template (routing_agent) vem do
    # Painel Admin via prompts.system_prompt_loader (EDI-71), com fallback local
    # hardcoded se o banco estiver indisponível — mesmo texto que vivia aqui antes.
    system_prompt = SystemMessage(content=carregar_routing_agent_prompt(
        intencao_anterior or "none (start of conversation)"
    ))

    # 3. Para o roteador, preserva a sequência AI(tool_calls)->ToolMessage e sanitiza.
    # Isso evita o erro 400 quando há tool_calls no histórico persistido.
    historico_com_tools = [
        m for m in state["messages"]
        if not (isinstance(m, AIMessage) and str(m.content).startswith("Routing decision:"))
    ]
    historico_bruto = trim_messages(
        historico_com_tools,
        strategy="last",
        token_counter=len,
        max_tokens=8,
        start_on="human",
        end_on=("human", "tool"),
        include_system=False,
    )
    historico_sanitizado = sanitize_for_openai_strict_format(historico_bruto)
    mensagens_para_ia = [system_prompt] + historico_sanitizado

    log_llm_prompt("routing_agent", tenant_id, mensagens_para_ia)
    resposta = llm.invoke(mensagens_para_ia)
    record_llm_usage(resposta, config, node_type="routing_agent")
    decisao = resposta.content.strip().upper()
    
    if "OPERATIONAL" in decisao:
        decisao = "OPERATIONAL"
    elif "INSTITUTIONAL" in decisao:
        decisao = "INSTITUTIONAL"
    elif "CHITCHAT" in decisao:
        decisao = "CHITCHAT"
    else:
        # Resposta do LLM não bateu com nenhuma das 3 classes esperadas: herda a
        # última intenção não-CHITCHAT em vez de cair às cegas em chitchat_node
        # (único nó sem RAG e sem tools — o pior destino possível quando o
        # roteador não conseguiu decidir).
        decisao = intencao_anterior or "INSTITUTIONAL"

    if decisao != "OPERATIONAL" and _cliente_pediu_acao_de_agenda(state["messages"]):
        print(
            f" -> 🛡️ [ROUTING_OVERRIDE] tenant_id={tenant_id} LLM classificou {decisao}, "
            f"mas a mensagem do cliente pede ação de agenda. Forçando OPERATIONAL."
        )
        decisao = "OPERATIONAL"

    print(f"\n --- [NÓ: routing_agent] Roteador definiu a intenção: [{decisao}] ---")
    get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="routing_agent").info(
        message=f"Routing decision: {decisao}",
        method="modules.ia.agent_graph.routing_agent",
        line=440,
        thread_id=thread_id,
        extra={"decision": decisao},
    )
    return {"messages": [AIMessage(content=f"Routing decision: {decisao}")]}


# ============================================================================
# PASSO 3: ARESTA CONDICIONAL (O Direcionador de Rotas)
# ============================================================================
def route_decision(state: AgentState):
    """
    Função que lê a decisão tomada pelo 'routing_agent' 
    e retorna o nome do próximo caminho que o grafo deve seguir.
    """
    print("\n --- [ARESTA CONDICIONAL] Calculando próximo nó do grafo... ---")
    # 1. Pegamos a última mensagem que o routing_agent salvou no estado
    ultima_mensagem = state["messages"][-1].content
    print(f"\n --- [ARESTA CONDICIONAL] Última mensagem: [{ultima_mensagem}] ---")
    # 2. Avaliamos o texto da decisão para escolher a rota
    if "OPERATIONAL" in ultima_mensagem:
        print(" -> Rota escolhida: Ir para o nó de dados operacionais.")
        return "operational_route"
        
    elif "INSTITUTIONAL" in ultima_mensagem:
        print(" -> Rota escolhida: Ir para o nó de dados institucionais.")
        return "institutional_route"
        
    else:
        print(" -> Rota escolhida: Ir para conversas casuais.")
        return "chitchat_route"
    

# ============================================================================
# PASSO 4: NÓ DE DADOS INSTITUCIONAIS (Busca Dinâmica no RAG + Histórico)
# ============================================================================
def institutional_node(state: AgentState, config: RunnableConfig):
    """
    Nó responsável por buscar informações no banco institucional/geral
    e responder à dúvida do usuário mantendo o contexto do histórico.
    """
    print("\n --- [NÓ: institutional_node] Buscando na base de conhecimento... ---")
    
    configurable = config.get("configurable", {})
    tenant_id = configurable.get("tenant_id", "default_tenant")
    
    # 1. Pegamos a pergunta original do usuário (última mensagem Human)
    pergunta_usuario = ""
    for msg in reversed(state["messages"]):
        if msg.type == "human":
            pergunta_usuario = msg.content
            break

    print(f" -> Buscando no DB por: '{pergunta_usuario}'")
    
    # 2. Busca RAG via MMR
    contexto_encontrado = vector_manager_global.search_context(pergunta_usuario,tenant_id, 10)
    contexto_formatado = "\n\n".join(contexto_encontrado)
    
    # 3. Formata o histórico recente de conversas para o LLM lembrar do passado
    historico_texto = ""
    for msg in state["messages"][:-1]:  # Pega todas exceto a última que acabamos de enviar
        if msg.type == "human":
            historico_texto += f"User: {msg.content}\n"
        elif msg.type == "ai" and not msg.content.startswith("Routing decision:"):
            historico_texto += f"Assistant: {msg.content}\n"

    # 4. Prompt institutional do tenant (vínculo próprio > fallback para o prompt/guardrails
    # do operational_node do tenant, ver FR-004) + RAG + Histórico de Conversa (EDI-42)
    # Data/hora reais também são passadas aqui (mesma fonte do operational_node):
    # sem isso o institutional_node não sabia que dia era "hoje" e aceitava datas
    # já passadas em pedidos de orçamento/cotação (ex.: "para março de 2026" com o
    # sistema já em setembro/2026).
    tabela_dias, hora_atual_str, data_hoje_iso = _tabela_calendario()
    prompt_final = carregar_institutional_prompt(
        tenant_id=tenant_id,
        contexto_formatado=contexto_formatado,
        historico_texto=historico_texto,
        pergunta_usuario=pergunta_usuario,
        tabela_calendario_str=tabela_dias,
        hora_atual_str=hora_atual_str,
        data_hoje_iso=data_hoje_iso,
    )
    # Reforça a regra anti-alucinação por cima do prompt carregado — necessário porque o
    # template (do banco ou local) não necessariamente a inclui, mesmo padrão do operational_node.
    prompt_final = f"{prompt_final}\n\n{carregar_groundedness_rule()}"
    prompt_final = f"{prompt_final}\n\n{carregar_no_deferred_reply_rule()}"
    prompt_final = f"{prompt_final}\n\n{carregar_past_booking_rule()}"
    prompt_final += _released_booking_block(tenant_id, configurable.get("base_thread_id"))

    log_llm_prompt("institutional_node", tenant_id, prompt_final)
    resposta_ia = llm.invoke(prompt_final)
    record_llm_usage(resposta_ia, config, node_type="institutional_node")
    print(" -> Resposta institucional formulada com sucesso!")
    return {"messages": [AIMessage(content=resposta_ia.content)]}



    
# ============================================================================
# PASSO 5: NÓ OPERACIONAL (Corrigido sem Loop Infinito)
# ============================================================================
def operational_node(state: AgentState, config: RunnableConfig):
    """
    Nó Operacional que preserva as ToolMessages no estado para evitar Loops Infinitos.
    """
    print("\n --- [NÓ: operational_node] Modelo avaliando fluxo de atendimento... ---")

    configurable = config.get("configurable", {})
    tenant_id = configurable.get("tenant_id", "default_tenant")
    thread_id = configurable.get("thread_id", "unknown")


    # Busca a última pergunta do usuário apenas para o RAG
    pergunta_usuario = ""
    for msg in reversed(state["messages"]):
        if msg.type == "human":
            pergunta_usuario = msg.content
            break

    contexto_encontrado = vector_manager_global.search_context(pergunta_usuario, tenant_id, 10)
    contexto_formatado = "\n\n".join(contexto_encontrado)

    # As tools são resolvidas ANTES do prompt para que BOOKING_INTEGRITY_RULE
    # só entre quando o tenant realmente tem agendamento habilitado.
    all_active_tools = get_active_tools(tenant_id, thread_id)

    tabela_dias, hora_atual_str, data_hoje_iso = _tabela_calendario()
    system_prompt_str = carregar_operacional_prompt(
                            tenant_id=tenant_id,
                            tabela_calendario_str=tabela_dias,
                            hora_atual_str=hora_atual_str,
                            data_hoje_iso=data_hoje_iso,
                            contexto_formatado=contexto_formatado
                        )

    # Reforça a regra anti-alucinação por cima do prompt carregado — necessário porque
    # carregar_operacional_prompt() pode devolver um prompt customizado do tenant vindo do
    # banco, que não necessariamente inclui a GROUNDEDNESS RULE presente no fallback local.
    system_prompt_str = f"{system_prompt_str}\n\n{carregar_groundedness_rule()}"
    system_prompt_str = f"{system_prompt_str}\n\n{carregar_no_deferred_reply_rule()}"
    system_prompt_str = f"{system_prompt_str}\n\n{carregar_past_booking_rule()}"
    system_prompt_str += _released_booking_block(tenant_id, configurable.get("base_thread_id"))
    if all_active_tools:
        system_prompt_str = f"{system_prompt_str}\n\n{carregar_booking_integrity_rule()}"
        system_prompt_str = f"{system_prompt_str}\n\n{carregar_booking_invite_rule()}"
    if any(getattr(t, "name", "") == "confirmar_presenca" for t in all_active_tools):
        system_prompt_str = f"{system_prompt_str}\n\n{carregar_presence_confirmation_rule()}"
    if any(getattr(t, "name", "") == "aceitar_vaga" for t in all_active_tools):
        system_prompt_str = f"{system_prompt_str}\n\n{carregar_waitlist_rule()}"

    # Injeta dados de contato já vistos na sessão para evitar perguntas repetidas.
    profile = extract_customer_profile(state["messages"])
    customer_context = build_customer_context_block(profile)
    if customer_context:
        system_prompt_str = f"{system_prompt_str}{customer_context}"

    # Injeta o resumo/fatos estruturados da sessão anterior (Camada 2 de memória, EDI-59),
    # se este cliente (base_thread_id) já tiver uma sessão expirada resumida anteriormente.
    base_thread_id = configurable.get("base_thread_id")
    if base_thread_id:
        previous_summary = get_latest_session_summary(base_thread_id)
        summary_context = build_session_summary_context_block(previous_summary)
        if summary_context:
            system_prompt_str = f"{system_prompt_str}{summary_context}"

    # 1. Filtramos as decisões do roteador das mensagens
    mensagens_chat = [
        m for m in state["messages"] 
        if not (isinstance(m, AIMessage) and str(m.content).startswith("Routing decision:"))
    ]
   # LINHAS DE ALTERAÇÃO - SUBSTITUIR A TRUNCAGEM MANUAL PELO TRIM_MESSAGES
    # COMENTÁRIO: Substitui o slice manual e o 'if' de shift pelo trim_messages nativo.
    # O 'token_counter=len' conta mensagens (não tokens), e o 'start_on="human"' garante
    # que o histórico nunca comece com ToolMessage órfã, recuando quantas posições forem necessárias.
    historico_bruto = trim_messages(
        mensagens_chat,
        strategy="last",
        token_counter=len,          # Trata cada mensagem como 1 unidade (corta por quantidade)
        max_tokens=95,               # Mantém janela maior para reduzir perda de contexto imediato
        start_on="human",            # Garante que o histórico corte sempre até achar uma mensagem do usuário
        end_on=("human", "tool"),    # Impede encerramento inválido em AIMessage sem resposta
        include_system=False         # O SystemMessage é montado separadamente na linha abaixo
    )
    historico_limitado = sanitize_for_openai_strict_format(historico_bruto)

    # 2. SEGREDO DO LANGGRAPH: Montamos o SystemMessage + TODO O HISTÓRICO REAL (incluindo ToolMessages)
    # REMOVER: mensagens_para_ia = [SystemMessage(content=system_prompt_str)] + mensagens_chat
    mensagens_para_ia = [SystemMessage(content=system_prompt_str)] + historico_limitado

    # 3. Disponibiliza somente as tools do backend configurado para o tenant.
    llm_dynamic = llm.bind_tools(all_active_tools, parallel_tool_calls=False)

    log_llm_prompt("operational_node", tenant_id, mensagens_para_ia)
    resposta_ia = llm_dynamic.invoke(mensagens_para_ia)
    record_llm_usage(resposta_ia, config, node_type="operational_node")

    # GUARDRAIL DE SAÍDA: resposta sem tool_calls que (a) vazou markup interno de
    # tool-calling no content, ou (b) afirma um resultado de agenda (consultado,
    # confirmado, reservado) sem nenhuma ToolMessage real neste turno. Em vez de
    # entregar isso ao cliente, força uma nova tentativa com tool_choice="required"
    # — só quando o tenant tem tools de agenda ativas, já que os dois cenários só
    # fazem sentido nesse contexto.
    guardrail_acionado = _resposta_sem_lastro_de_tool(resposta_ia, historico_limitado)
    if guardrail_acionado and all_active_tools:
        print(
            f" -> 🛡️ [GUARDRAIL] Resposta sem tool_calls reprovada ({guardrail_acionado}): "
            f"{resposta_ia.content!r}. Forçando nova tentativa com tool_choice='required'."
        )
        get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="operational_node").warn(
            message=f"Guardrail triggered: {guardrail_acionado}",
            method="modules.ia.agent_graph.operational_node",
            line=630,
            thread_id=thread_id,
            extra={"reason": guardrail_acionado, "content": resposta_ia.content},
        )
        llm_forcado = llm.bind_tools(all_active_tools, tool_choice="required", parallel_tool_calls=False)
        resposta_ia = llm_forcado.invoke(mensagens_para_ia)
        record_llm_usage(resposta_ia, config, node_type="operational_node")

        # Se mesmo forçado o modelo ainda não produziu tool_calls (ou repetiu o
        # vazamento), não arriscamos mandar o conteúdo ao cliente — substitui por
        # um pedido de repetição e loga como erro para investigação.
        if not (hasattr(resposta_ia, "tool_calls") and resposta_ia.tool_calls):
            print(
                f" -> ❌ [GUARDRAIL] tool_choice='required' não corrigiu a resposta "
                f"(tenant_id={tenant_id}). Bloqueando envio do conteúdo original."
            )
            get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="operational_node").error(
                message="Guardrail unresolved after tool_choice=required",
                method="modules.ia.agent_graph.operational_node",
                line=644,
                thread_id=thread_id,
                extra={"error": "GUARDRAIL_UNRESOLVED"},
            )
            resposta_ia = AIMessage(content=(
                "Desculpa, tive um problema para verificar isso agora. Pode repetir "
                "sua última mensagem, por favor?"
            ))
    elif guardrail_acionado == "markup_leak":
        # Vazamento de markup sem nenhuma tool ativa pra forçar (cenário raro:
        # tenant sem agenda configurada). Não há o que re-tentar — só barra o lixo.
        print(
            f" -> ❌ [GUARDRAIL] Vazamento de markup sem tools ativas (tenant_id={tenant_id}). "
            f"Bloqueando envio do conteúdo original: {resposta_ia.content!r}"
        )
        get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="operational_node").error(
            message="Markup leak with no active tools",
            method="modules.ia.agent_graph.operational_node",
            line=655,
            thread_id=thread_id,
            extra={"error": "MARKUP_LEAK", "content": resposta_ia.content},
        )
        resposta_ia = AIMessage(content=(
            "Desculpa, tive um problema para processar isso agora. Pode repetir "
            "sua última mensagem, por favor?"
        ))

    # BLINDAGEM: Se o modelo ignorar a instrução do prompt e ainda assim mandar várias
    # tool calls de uma vez, mantemos apenas a primeira. O ideal é que o PROMPT já
    # oriente o modelo a pedir ao cliente para enviar um agendamento por vez quando
    # detectar múltiplos pedidos na mesma mensagem — isso aqui é só a última linha
    # de defesa, não a solução principal.
    if hasattr(resposta_ia, "tool_calls") and resposta_ia.tool_calls and len(resposta_ia.tool_calls) > 1:
        total_recebido = len(resposta_ia.tool_calls)
        descartadas = resposta_ia.tool_calls[1:]
        print(f" -> 🛡️ [GUARDRAIL] Modelo tentou {total_recebido} tool calls em paralelo apesar "
              f"da instrução do prompt. Mantendo: {resposta_ia.tool_calls[0]['name']}. "
              f"Descartadas: {[tc['name'] for tc in descartadas]}")

        resposta_ia.tool_calls = resposta_ia.tool_calls[:1]

        if "tool_calls" in resposta_ia.additional_kwargs:
            resposta_ia.additional_kwargs["tool_calls"] = resposta_ia.additional_kwargs["tool_calls"][:1]

    if hasattr(resposta_ia, 'tool_calls') and resposta_ia.tool_calls:
        print(f" -> 🚀 TOOL CALL DISPARADO AUTONOMAMENTE: {resposta_ia.tool_calls}")
    else:
        print(" -> LLM gerou resposta em texto (nenhuma tool foi chamada).")

    return {"messages": [resposta_ia]}

# ============================================================================
# PASSO 5.5: calendar_judge_agent (EDI-72)
# ============================================================================
# O guardrail de regex acima (BOOKING_CONFIRMATION_CLAIM_PATTERN) e o retry com
# tool_choice="required" já reduzem bastante o problema, mas ambos dependem da
# mesma heurística de texto — e regex nunca cobre 100% da paráfrase em PT-BR
# livre (foi exatamente esse o furo do incidente real do EDI-72: "Seu
# agendamento FOI confirmado" não batia com o padrão antigo).
#
# calendar_judge_agent troca a prova por "existe ToolMessage no turno" (estado
# local, pode estar certo por acidente) por uma prova real: consulta a mesma
# integração usada por consultar_agenda (Google Calendar) usando tenant_id +
# telefone do cliente + período alegado como chave — nunca thread_id, que não é
# persistido no evento (ver research.md > Decisão 1).
JUDGE_MAX_REDIRECTS = 1  # limite de redirecionamentos por turno — evita loop se o modelo narrar fantasma de novo


def _tipo_acao_alegada(texto: str) -> Literal["create", "cancel", "reschedule"]:
    """Classifica heuristicamente qual ação de calendário o texto está alegando,
    só para decidir COMO verificar (ausência vs presença do evento) — não decide
    se o guardrail dispara, isso continua sendo _resposta_sem_lastro_de_tool."""
    texto_lower = texto.lower()
    if "reagend" in texto_lower:
        return "reschedule"
    if "cancelad" in texto_lower or "cancelamento" in texto_lower:
        return "cancel"
    return "create"


class _PeriodoAlegado(BaseModel):
    start_time: Optional[str] = Field(
        default=None,
        description=(
            "Data/hora inicial ISO 8601 (YYYY-MM-DDTHH:MM:SS-03:00) do horário alegado no "
            "texto, calculada a partir da tabela de referência de datas. null se não for "
            "possível determinar com confiança."
        ),
    )
    end_time: Optional[str] = Field(
        default=None,
        description=(
            "Data/hora final ISO 8601 do horário alegado (30 minutos após o início, se a "
            "duração não for mencionada). null se não for possível determinar com confiança."
        ),
    )


def _extrair_periodo_alegado(
    texto_resposta: str,
    tabela_calendario_str,
    qual: Literal["principal", "antigo", "novo"] = "principal",
) -> tuple[Optional[str], Optional[str]]:
    """LLM call curto e determinístico (temperature=0, saída estruturada) para
    resolver o período ISO alegado no texto — não regex sobre linguagem natural
    (research.md > Decisão 2). Usado tanto para criar/cancelar (um período) quanto
    para reagendar (chamado duas vezes: uma para o horário antigo, outra para o
    novo)."""
    if llm is None:
        return None, None

    instrucao_extra = ""
    if qual == "antigo":
        instrucao_extra = (
            "Extraia especificamente o horário ANTIGO/ORIGINAL que está sendo substituído "
            "(não o novo horário para o qual o cliente foi reagendado)."
        )
    elif qual == "novo":
        instrucao_extra = (
            "Extraia especificamente o NOVO horário para o qual o agendamento foi movido "
            "(não o horário antigo/original)."
        )

    prompt = (
        "Extraia o período (data/hora de início e fim) do agendamento mencionado no texto "
        "abaixo. Use a tabela de referência de datas para resolver termos relativos "
        f"(amanhã, quinta-feira, etc). {instrucao_extra}\n\n"
        f"TABELA DE REFERÊNCIA:\n{tabela_calendario_str}\n\n"
        f"TEXTO:\n{texto_resposta}\n\n"
        "Se não for possível determinar o horário com confiança, retorne null nos dois campos."
    )

    try:
        # method="function_calling": o modo default (json_schema) não é suportado
        # pelo endpoint da DeepSeek ("This response_format type is unavailable now"),
        # o que fazia _extrair_periodo_alegado falhar sempre com extraction_failed.
        extrator = llm.with_structured_output(_PeriodoAlegado, method="function_calling")
        resultado = extrator.invoke(prompt)
        return resultado.start_time, resultado.end_time
    except Exception as e:
        print(f" -> ⚠️ [CALENDAR_JUDGE] Falha ao extrair período alegado ({qual}): {e}")
        return None, None


def _verificar_acao_calendario(
    tenant_id: str,
    customer_phone: Optional[str],
    start_time: Optional[str],
    end_time: Optional[str],
    action_type: Literal["create", "cancel"],
    thread_id: str = "unknown",
) -> Literal["confirmed", "not_confirmed", "extraction_failed"]:
    """Consulta a integração real (mesmo backend de consultar_agenda) e decide se
    a ação alegada realmente ocorreu. Chave: tenant_id (calendário certo) +
    customer_phone (via parâmetro `query`, já suportado por list_events) + período
    — nunca thread_id, que não existe no evento do Google Calendar."""
    if not customer_phone or not start_time or not end_time:
        return "extraction_failed"
    if tenant_service is None or calendar_service is None:
        return "extraction_failed"

    tenant = tenant_service.get_tenant_by_id(tenant_id)
    google_calendar_id = tenant.get("google_calendar_id") if tenant else None
    if not google_calendar_id:
        return "extraction_failed"

    try:
        events = calendar_service.list_events(
            calendar_id=google_calendar_id,
            start_time=start_time,
            end_time=end_time,
            query=customer_phone,
            tenant_id=tenant_id,
            thread_id=thread_id,
        )
    except Exception as e:
        print(f" -> ⚠️ [CALENDAR_JUDGE] Erro ao consultar o Google Calendar: {e}")
        return "extraction_failed"

    evento_existe = bool(events)
    if action_type == "cancel":
        return "confirmed" if not evento_existe else "not_confirmed"
    return "confirmed" if evento_existe else "not_confirmed"


def calendar_judge_agent(state: AgentState, config: RunnableConfig):
    """Nó que verifica, contra o Google Calendar real, se a última resposta
    (uma confirmação/consulta/cancelamento sem tool_calls no turno) corresponde a
    uma ação que de fato ocorreu. Só é alcançado quando o roteamento condicional
    de operational_node/institutional_node/chitchat_node já detectou o padrão de
    confirmação sem lastro (_resposta_sem_lastro_de_tool) — ver wiring do grafo."""
    print("\n --- [NÓ: calendar_judge_agent] Verificando ação de calendário na integração real... ---")

    configurable = config.get("configurable", {})
    tenant_id = configurable.get("tenant_id", "default_tenant")
    thread_id = configurable.get("thread_id", "unknown")

    ultima_mensagem = state["messages"][-1]
    conteudo = ultima_mensagem.content if isinstance(ultima_mensagem.content, str) else ""
    action_type = _tipo_acao_alegada(conteudo)

    tabela_dias, _, _ = _tabela_calendario()
    profile = extract_customer_profile(state["messages"])
    telefone = profile.get("telefone")

    if action_type == "reschedule":
        antigo_inicio, antigo_fim = _extrair_periodo_alegado(conteudo, tabela_dias, qual="antigo")
        novo_inicio, novo_fim = _extrair_periodo_alegado(conteudo, tabela_dias, qual="novo")
        resultado_antigo = _verificar_acao_calendario(
            tenant_id, telefone, antigo_inicio, antigo_fim, "cancel", thread_id
        )
        resultado_novo = _verificar_acao_calendario(
            tenant_id, telefone, novo_inicio, novo_fim, "create", thread_id
        )
        if resultado_antigo == "confirmed" and resultado_novo == "confirmed":
            resultado = "confirmed"
        else:
            resultado = "not_confirmed"
    else:
        inicio, fim = _extrair_periodo_alegado(conteudo, tabela_dias)
        resultado = _verificar_acao_calendario(tenant_id, telefone, inicio, fim, action_type, thread_id)

    redirect_count = state.get("judge_redirect_count", 0)

    print(
        f" -> 🔎 [CALENDAR_JUDGE] tenant_id={tenant_id} thread_id={thread_id!r} "
        f"action_type={action_type} resultado={resultado} redirect_count={redirect_count}"
    )
    get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="calendar_judge_agent").info(
        message=f"Calendar judge verification: {resultado}",
        method="modules.ia.agent_graph.calendar_judge_agent",
        line=0,
        thread_id=thread_id,
        extra={"action_type": action_type, "result": resultado, "redirect_count": redirect_count},
    )

    if resultado == "confirmed":
        return {"judge_verdict": "confirmed", "judge_redirect_count": 0}

    if redirect_count >= JUDGE_MAX_REDIRECTS:
        print(
            f" -> ❌ [CALENDAR_JUDGE] Limite de retentativas atingido (tenant_id={tenant_id}). "
            f"Bloqueando resposta não verificada."
        )
        get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="calendar_judge_agent").error(
            message="Calendar judge unresolved after max redirects",
            method="modules.ia.agent_graph.calendar_judge_agent",
            line=0,
            thread_id=thread_id,
            extra={"action_type": action_type},
        )
        return {
            "judge_verdict": "blocked",
            "judge_redirect_count": 0,
            "messages": [AIMessage(content=(
                "Desculpa, tive um problema para verificar isso agora. Pode repetir "
                "sua última mensagem, por favor?"
            ))],
        }

    return {"judge_verdict": "redirect", "judge_redirect_count": redirect_count + 1}


def _post_judge_router(state: AgentState) -> str:
    """Lê o veredito que calendar_judge_agent acabou de gravar no state."""
    if state.get("judge_verdict") == "redirect":
        return "operational_node"
    return "end"


def _operational_output_router(state: AgentState, config: RunnableConfig) -> str:
    """Substitui o `tools_condition` puro na saída de operational_node: quando não
    há tool_calls pendentes, verifica se a resposta tem cara de confirmação sem
    lastro e, se sim, passa por calendar_judge_agent antes de liberar para END."""
    if tools_condition(state) == "tools":
        return "tools"

    ultima_mensagem = state["messages"][-1]
    guardrail_acionado = _resposta_sem_lastro_de_tool(ultima_mensagem, state["messages"])
    if not guardrail_acionado:
        return "end"

    configurable = config.get("configurable", {})
    tenant_id = configurable.get("tenant_id", "default_tenant")
    thread_id = configurable.get("thread_id", "unknown")
    if not get_active_tools(tenant_id):
        return "end"

    # Mesma tag [CALENDAR_GUARDRAIL_REDIRECT] usada por institutional_node/chitchat_node
    # (EDI-61) — grepável de forma única independente de qual nó disparou o juiz.
    trecho = ultima_mensagem.content if isinstance(ultima_mensagem.content, str) else str(ultima_mensagem.content)
    trecho = trecho[:200]
    print(
        f" -> 🛡️ [CALENDAR_GUARDRAIL_REDIRECT] node=operational_node tenant_id={tenant_id} "
        f"thread_id={thread_id!r} motivo={guardrail_acionado} trecho={trecho!r}. "
        f"Redirecionando para calendar_judge_agent verificar a ação real de calendário "
        f"antes de responder ao cliente."
    )
    get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="operational_node").warn(
        message=f"Calendar guardrail redirect: {guardrail_acionado}",
        method="modules.ia.agent_graph._operational_output_router",
        line=0,
        thread_id=thread_id,
        extra={"reason": guardrail_acionado, "excerpt": trecho, "redirected_to": "calendar_judge_agent"},
    )

    return "calendar_judge_agent"


# ============================================================================
# PASSO 6: NÓ DE CONVERSAS CASUAIS (Chitchat)
# ============================================================================
def chitchat_node(state: AgentState, config: RunnableConfig):
    """
    Nó de conversa casual/chitchat protegido com SystemMessage e Guardrails.
    """
    print("\n --- [NÓ: chitchat_node] Processando conversa casual... ---")

    configurable = config.get("configurable", {})
    tenant_id = configurable.get("tenant_id", "default_tenant")
    thread_id = configurable.get("thread_id", "unknown")

    # 1. Carrega o prompt do chitchat_node do tenant (vínculo próprio > padrão do nó >
    # texto fixo local), já com os guardrails aplicáveis embutidos (EDI-42)
    system_prompt_str = carregar_chitchat_prompt(tenant_id)

    # Mesmo padrão do institutional_node: reforça a regra por cima do prompt carregado,
    # porque o template (do banco ou local) não necessariamente a inclui.
    system_prompt_str = f"{system_prompt_str}\n\n{carregar_chitchat_no_knowledge_rule()}"
    system_prompt_str = f"{system_prompt_str}\n\n{carregar_no_deferred_reply_rule()}"
    system_prompt_str = f"{system_prompt_str}\n\n{carregar_past_booking_rule()}"
    system_prompt_str += _released_booking_block(tenant_id, configurable.get("base_thread_id"))

    # 2. Preserva histórico real (incluindo ToolMessages) e sanitiza sequência.
    historico_com_tools = [
        msg for msg in state["messages"]
        if not (isinstance(msg, AIMessage) and str(msg.content).startswith("Routing decision:"))
    ]
    historico_bruto = trim_messages(
        historico_com_tools,
        strategy="last",
        token_counter=len,
        max_tokens=6,
        start_on="human",
        end_on=("human", "tool"),
        include_system=False,
    )
    historico_sanitizado = sanitize_for_openai_strict_format(historico_bruto)

    # 3. MONTA O PROMPT CORRETO COMO SystemMessage (E NÃO AIMessage)
    system_prompt = SystemMessage(content=system_prompt_str)

    # Envia o SystemMessage no topo + histórico sanitizado
    mensagens_para_ia = [system_prompt] + historico_sanitizado
    
    try:
        log_llm_prompt("chitchat_node", tenant_id, mensagens_para_ia)
        resposta_ia = llm.invoke(mensagens_para_ia)
        record_llm_usage(resposta_ia, config, node_type="chitchat_node")
        print(" -> Resposta casual/guardrail gerada com sucesso!")
        return {"messages": [AIMessage(content=resposta_ia.content)]}
    except Exception as e:
        print(f" ⚠️ ERRO NO CHITCHAT_NODE: {str(e)}")
        get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="chitchat_node").error(
            message=f"Chitchat node error: {e}",
            method="modules.ia.agent_graph.chitchat_node",
            line=758,
            thread_id=thread_id,
            extra={"error": str(e)},
        )
        # Fallback seguro caso a API da LLM oscile no chitchat
        return {"messages": [AIMessage(content="Meu foco é exclusivo no atendimento e agendamento de serviços da empresa. Como posso te ajudar com nossos horários ou serviços hoje?")]}


# ============================================================================
# PASSO 6.5: ARESTA CONDICIONAL DE SAÍDA DE institutional_node/chitchat_node (EDI-61)
# ============================================================================
# institutional_node e chitchat_node NUNCA têm tools de calendário vinculadas
# (de propósito — ver docstring de operational_node) e por isso não podem executar
# nenhuma ação real de agenda. Se o routing_agent errar a classificação de um turno
# que na verdade é operacional (ex.: cliente confirmando e-mail/nome/horário em
# mensagens curtas), o LLM desses nós pode NARRAR uma confirmação/consulta de agenda
# em texto sem que nada tenha acontecido de fato no Google Calendar — o "agendamento
# fantasma" do EDI-61.
#
# Em vez de vincular tools de calendário aqui também (o que duplicaria as regras de
# negócio que só existem no operational_node: múltiplos agendamentos, privacidade de
# calendário, horário de funcionamento, SESSION CONTACT MEMORY, guardrail de lastro,
# retry com tool_choice="required"), reaproveitamos a MESMA detecção heurística já
# usada dentro do operational_node (_resposta_sem_lastro_de_tool) e, se ela disparar,
# redirecionamos o turno para calendar_judge_agent (EDI-72) — que verifica de fato
# contra o Google Calendar antes de decidir entre liberar a resposta ou mandar para
# operational_node executar a ação real. O cliente só vê a última mensagem do estado
# final (ver modules/webhook/whatsapp.py), então mesmo a resposta alucinada deste nó
# nunca chega até ele.
def _make_pre_end_guardrail_router(node_name: str):
    """Fábrica da função de roteamento condicional pós-nó para institutional_node/chitchat_node."""

    def _router(state: AgentState, config: RunnableConfig) -> str:
        ultima_mensagem = state["messages"][-1]
        guardrail_acionado = _resposta_sem_lastro_de_tool(ultima_mensagem, state["messages"])

        if not guardrail_acionado:
            return "end"

        configurable = config.get("configurable", {})
        tenant_id = configurable.get("tenant_id", "default_tenant")

        # Só há para onde redirecionar se o tenant realmente tiver agenda habilitada —
        # sem tools de calendário ativas, operational_node não teria nada a executar
        # (mesmo comportamento de hoje para esses tenants; ver spec > Edge Cases).
        if not get_active_tools(tenant_id):
            return "end"

        thread_id = configurable.get("thread_id", "unknown")
        trecho = (ultima_mensagem.content or "")
        if not isinstance(trecho, str):
            trecho = str(trecho)
        trecho = trecho[:200]
        print(
            f" -> 🛡️ [CALENDAR_GUARDRAIL_REDIRECT] node={node_name} tenant_id={tenant_id} "
            f"thread_id={thread_id!r} motivo={guardrail_acionado} trecho={trecho!r}. "
            f"Redirecionando para calendar_judge_agent verificar a ação real de calendário "
            f"antes de responder ao cliente."
        )
        get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent=node_name).warn(
            message=f"Calendar guardrail redirect: {guardrail_acionado}",
            method="modules.ia.agent_graph._make_pre_end_guardrail_router",
            line=808,
            thread_id=thread_id,
            extra={"reason": guardrail_acionado, "excerpt": trecho, "redirected_to": "calendar_judge_agent"},
        )
        return "calendar_judge_agent"

    return _router


_institutional_output_router = _make_pre_end_guardrail_router("institutional_node")
_chitchat_output_router = _make_pre_end_guardrail_router("chitchat_node")


# ============================================================================
# PASSO 7: CONSTRUÇÃO E COMPILAÇÃO DO GRAFO (Fiação do LangGraph)
# ============================================================================

# O Nó de Ferramentas precisa conseguir executar a ferramenta chamada.
# Função auxiliar para mapear dinamicamente a execução de ferramentas no ToolNode:
def dynamic_tool_node(state: AgentState, config: RunnableConfig):
    configurable = config.get("configurable", {})
    tenant_id = configurable.get("tenant_id", "default_tenant")
    thread_id = configurable.get("thread_id", "unknown")

    # O perfil do cliente (e-mail/telefone informados na conversa) e o número do canal
    # WhatsApp vão para as tools de agenda para que só eventos DELE sejam exibidos com
    # detalhes ou cancelados (ver modules/agendamento/tools/google_calendario/ownership.py).
    active_tools = get_active_tools(
        tenant_id,
        thread_id,
        customer_profile=extract_customer_profile(state["messages"]),
        base_thread_id=configurable.get("base_thread_id"),
    )

    node = ToolNode(tools=active_tools, handle_tool_errors=True)
    result = node.invoke(state)

    for message in result.get("messages", []):
        print(
            f" -> [TOOL RESULT] tenant_id={tenant_id} "
            f"tool={getattr(message, 'name', None)!r} "
            f"tool_call_id={getattr(message, 'tool_call_id', None)!r} "
            f"content={message.content!r}"
        )

    return result

builder = StateGraph(AgentState)

builder.add_node("routing_agent", routing_agent)
builder.add_node("institutional_node", institutional_node)
builder.add_node("operational_node", operational_node)
builder.add_node("chitchat_node", chitchat_node)
builder.add_node("calendar_judge_agent", calendar_judge_agent)
builder.add_node("tools", dynamic_tool_node)

builder.set_entry_point("routing_agent")

builder.add_conditional_edges(
    "routing_agent",
    route_decision,
    {
        "operational_route": "operational_node",
        "institutional_route": "institutional_node",
        "chitchat_route": "chitchat_node"
    }
)

# EDI-72: quando operational_node termina sem tool_calls pendentes, não vai mais
# direto para END — _operational_output_router verifica se a resposta tem cara de
# confirmação sem lastro e, se sim, passa por calendar_judge_agent antes de liberar
# (ver definição do router acima, junto de calendar_judge_agent).
builder.add_conditional_edges(
    "operational_node",
    _operational_output_router,
    {
        "tools": "tools",
        "calendar_judge_agent": "calendar_judge_agent",
        "end": END,
    }
)

builder.add_edge("tools", "operational_node")

# EDI-61/EDI-72: em vez de ir sempre para END, institutional_node/chitchat_node passam
# pelo guardrail de "confirmação sem lastro de tool" (ver _make_pre_end_guardrail_router
# acima) — se disparar e o tenant tiver agenda habilitada, o turno é redirecionado para
# calendar_judge_agent, que verifica de fato contra o Google Calendar antes de decidir
# entre liberar a resposta ou mandar para operational_node executar a ação real.
builder.add_conditional_edges(
    "institutional_node",
    _institutional_output_router,
    {
        "calendar_judge_agent": "calendar_judge_agent",
        "end": END,
    },
)
builder.add_conditional_edges(
    "chitchat_node",
    _chitchat_output_router,
    {
        "calendar_judge_agent": "calendar_judge_agent",
        "end": END,
    },
)

# EDI-72: calendar_judge_agent decide, com base no veredito que ele mesmo gravou no
# state (judge_verdict), entre liberar a resposta (END) ou mandar de volta para
# operational_node executar a ação real de calendário.
builder.add_conditional_edges(
    "calendar_judge_agent",
    _post_judge_router,
    {
        "operational_node": "operational_node",
        "end": END,
    },
)

# ============================================================================
# LIMITE DE EXECUÇÕES SIMULTÂNEAS DO GRAFO (site + WhatsApp, mesmo processo)
# ============================================================================
# Cada mensagem roda o grafo inteiro numa thread (embeddings HuggingFace/torch + LLM +
# Postgres + Google). Em 16/11/2026, 5 mensagens simultâneas no chat do site foram
# seguidas de 502 em toda a API (processo caiu). Este semáforo segura o excesso numa
# fila curta em vez de deixar todas as execuções disputarem CPU/RAM ao mesmo tempo.
GRAPH_MAX_CONCURRENCY = max(1, int(os.getenv("GRAPH_MAX_CONCURRENCY", "3")))
_graph_slots = threading.BoundedSemaphore(GRAPH_MAX_CONCURRENCY)


def invoke_graph_limited(graph_app, estado_inicial, configuracao_requisicao):
    """Chamada BLOQUEANTE (rodar via asyncio.to_thread) do graph_app.invoke() que
    respeita GRAPH_MAX_CONCURRENCY. O slot é segurado pela própria thread, então uma
    execução que estourou o timeout do endpoint continua contando até terminar."""
    if graph_app is None:
        raise ValueError("O grafo compilado não foi inicializado corretamente.")
    invoke_fn = getattr(graph_app, "invoke", None)
    if invoke_fn is None:
        raise ValueError("O grafo compilado não expõe o método invoke().")
    with _graph_slots:
        return invoke_fn(estado_inicial, configuracao_requisicao)


def get_compiled_graph():
    """
    Instancia o Pool de conexões do PostgreSQL e compila o Grafo
    usando o PostgresSaver para persistência real do histórico.
    """
    connection_kwargs = {
        "autocommit": True,
        "prepare_threshold": 0,
    }

    # Pool de verdade (não uma única conexão crua): no incidente de
    # 2026-09-12 o Postgres derrubou a conexão única do checkpointer com
    # `AdminShutdown` (restart/manutenção) e o processo ficou preso nela para
    # sempre, derrubando todo `/api/v1/chat` até o restart manual do
    # container. Com `check=ConnectionPool.check_connection`, cada operação
    # valida a conexão antes de usá-la e o pool descarta/reabre sozinho as
    # que caírem — PostgresSaver aceita um ConnectionPool nativamente.
    pool = ConnectionPool(
        conninfo=DB_URI,
        kwargs=connection_kwargs,
        min_size=1,
        max_size=10,
        check=ConnectionPool.check_connection,
        open=True,
    )
    checkpointer = PostgresSaver(pool)

    # Cria automaticamente as tabelas do LangGraph no Postgres se não existirem
    checkpointer.setup()

    # Compila e retorna o grafo com memória persistente
    return builder.compile(checkpointer=checkpointer)

# ============================================================================
# EXECUÇÃO DO AGENTE (Simulando uma chamada de API Multi-Tenant)
# ============================================================================
if __name__ == "__main__":
    print("\n" + "=" * 60)
    print(" INICIALIZANDO SINCRO-AGENTE DINÂMICO (MULTI-TENANT)")
    print("=" * 60)

    # Compilamos o grafo com o PostgresSaver
    app_graph = get_compiled_graph()

    pergunta_teste = "Quero cortar o cabelo e fazer a unha na quinta-feira às 16h, é possível? E qual o preço do Corte Degradê?"
    
    estado_inicial = {
        "messages": [HumanMessage(content=pergunta_teste)],
        "current_date": "",
        "selected_slot": "",
        "alternatives_suggested": []
    }

    # IMPORTANTE: O PostgresSaver exige 'thread_id' para saber em qual linha do banco gravar!
    configuracao_requisicao = {
        "configurable": {
            "tenant_id": "interasis_barber",
            "thread_id": "sessao_teste_123"
        }
    }

    print(f"\nDisparando pergunta ao Grafo para o Tenant [{configuracao_requisicao['configurable']['tenant_id']}]:")
    print(f" -> Pergunta: '{pergunta_teste}'")
    
    # Executando o grafo persistido
    resultado = app_graph.invoke(estado_inicial, configuracao_requisicao)

    print("\n" + "=" * 60)
    print(" FLUXO DO GRAFO FINALIZADO COM SUCESSO!")
    print("=" * 60)
    
    resposta_final = resultado["messages"][-1].content
    print(f"\n🤖 RESPOSTA FINAL DO AGENTE:\n{resposta_final}\n")