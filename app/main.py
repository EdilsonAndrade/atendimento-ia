# Ponto de Entrada que inicializa a aplicação FastAPI e registra os endpoints da versão 1 (v1) da API.
# main.py
import asyncio
import logging
import uvicorn
import os
# jwt: A biblioteca PyJWT que vai criar (encode) e ler (decode) os nossos tokens criptografados.
import jwt
from fastapi import Depends, FastAPI
from app.core.config import settings
from app.api.v1.router import api_router
from fastapi.openapi.docs import get_swagger_ui_html, get_redoc_html
from fastapi.middleware.cors import CORSMiddleware
from app.core.widget_cors import WidgetCORSMiddleware
from dotenv import load_dotenv
from app.core.security import get_swagger_credentials
from app.api.v1.webhooks.whatsapp import router as whatsapp_router
from app.api.v1.endpoints.evolution_whatsapp_instances import router as evolution_instances_router
from app.api.v1.endpoints.tenant import router as tenant_router
from app.api.v1.endpoints.global_notification_recipients import router as global_notification_recipients_router
from app.api.v1.endpoints.prompt_manager import router as prompt_manager_router
from app.api.v1.endpoints.system_prompts import router as system_prompts_router
from app.api.v1.endpoints.knowledge_base import router as knowledge_base_router
from app.api.v1.endpoints.client_auth import router as client_auth_router
from app.api.v1.endpoints.tenant_users import router as tenant_users_router
from app.api.v1.endpoints.portal_settings import router as portal_settings_router
from app.api.v1.endpoints.billing import (
    admin_subscription_router as billing_admin_subscription_router,
    client_router as billing_client_router,
    plans_router as billing_plans_router,
)
from app.api.v1.webhooks.asaas import router as asaas_webhook_router
from app.api.v1.endpoints.client_whatsapp_qr import router as client_whatsapp_qr_router
from app.api.v1.endpoints.client_whatsapp_official import router as client_whatsapp_official_router
from app.api.v1.endpoints.whatsapp_templates import (
    admin_router as whatsapp_templates_admin_router,
    admin_suggestions_router as whatsapp_template_suggestions_admin_router,
    client_router as whatsapp_templates_client_router,
)
from app.api.v1.webhooks.whatsapp_meta import router as whatsapp_meta_router
from app.api.v1.endpoints.presence import (
    admin_router as presence_admin_router,
    public_router as presence_public_router,
)
from app.api.v1.endpoints.appointment_confirmation import (
    admin_router as appointment_confirmation_admin_router,
    client_router as appointment_confirmation_client_router,
)
from app.api.v1.endpoints.lead_recovery import admin_router as recovery_admin_router
from app.api.v1.endpoints.return_reminder import admin_router as return_admin_router
from app.api.v1.endpoints.results_panel import (
    admin_router as results_admin_router,
    client_router as results_client_router,
)
from app.api.v1.endpoints.waitlist import (
    admin_router as waitlist_admin_router,
    public_router as waitlist_public_router,
)
from modules.presence_confirmation.composition import register_button_handler, start_presence_worker
from app.api.v1.endpoints.conversation_control import (
    admin_router as conversation_control_admin_router,
    client_router as conversation_control_client_router,
)
from app.api.v1.endpoints.conversation_history import router as conversation_history_router
from app.api.v1.endpoints.follow_up_queue import (
    global_router as follow_up_queue_global_router,
    router as follow_up_queue_router,
)
from fastapi import FastAPI, Depends
from slowapi import _rate_limit_exceeded_handler
# get_remote_address: Função que pega o IP real do usuário (ignorando proxies se configurado certo).
from slowapi.util import get_remote_address
# RateLimitExceeded: O erro disparado quando o usuário passa do limite.
from slowapi.errors import RateLimitExceeded
from modules.token.token_verify import verificar_token
from app.core.limiter import limiter
from app.core.observability import init_observability, start_observability_flush, shutdown_observability
from infrastructure.connection import get_db_connection
from modules.prompt_manager.prompt_manager_repository import PromptManagerRepository
from prompts.load_prompt import (
    CHITCHAT_PROMPT_PATH,
    GUARDRAIL_PATH,
    INSTITUTIONAL_PROMPT_PATH,
    PROMPT_PATH,
)
# COMENTÁRIO: Carrega as variáveis declaradas no arquivo .env
load_dotenv()

# Sem isso, logger.info/error via logging.getLogger ficam mudos (root logger
# sem handler cai no nível WARNING por padrão) — mesmo ajuste já feito nos
# workers (ver workers/token_usage_retry_worker.py e workers/conversation_history_purge.py).
logging.basicConfig(level=logging.INFO)

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.PROJECT_VERSION,
    description=settings.PROJECT_DESCRIPTION,
    docs_url=None,
    redoc_url=None,
    openapi_url="/openapi.json"  # COMENTÁRIO: O esquema do OpenAPI continua em /openapi.json
)

# Constrói o LogService (sem iniciar a task de flush — ver start_observability_flush)
init_observability()

# ==============================================================================
# CONFIGURANDO O APP PARA USAR O LIMITADOR
# ==============================================================================
# Avisa o FastAPI que o limitador existe e que deve usar a mensagem padrão de erro
app.state.limiter = limiter

app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


    
# COMENTÁRIO: Rota protegida do Swagger UI
@app.get("/docs", include_in_schema=False)
async def get_swagger_documentation(username: str = Depends(get_swagger_credentials)):
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title=app.title + " - Swagger UI"
    )

# COMENTÁRIO: Rota protegida do Redoc
@app.get("/redoc", include_in_schema=False)
async def get_redoc_documentation(username: str = Depends(get_swagger_credentials)):
    return get_redoc_html(
        openapi_url="/openapi.json",
        title=app.title + " - ReDoc"
    )
# COMENTÁRIO: Lista de origens permitidas pelo CORS contendo portas locais de desenvolvimento e subdomínios de produção
origins = [
    "http://localhost:3000",
    "http://localhost:3001",
    "http://localhost:8000",
    "http://localhost:8001",  # Adicionado para suportar testes locais em porta alternativa
    "http://127.0.0.1:8001",  # Adicionado para evitar bloqueio ao chamar via IP local em testes
    "https://interasisai.com.br",
    "https://www.interasisai.com.br",
    "http://interasisai.com.br",
    "https://api.interasisai.com.br",  # Adicionado subdomínio da API em produção
    "http://api.interasisai.com.br"
]


app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],  # Permite todos os métodos (GET, POST, OPTIONS, DELETE, etc.)
    allow_headers=["*"],  # Permite todos os headers (incluindo X-Tenant-ID, Content-Type, etc.)
    
)
app.add_middleware(WidgetCORSMiddleware)
app.include_router(
    whatsapp_router,
    prefix="/api/v1",
    tags=["Webhooks WhatsApp"]
)
app.include_router(
    evolution_instances_router,
    prefix="/api/v1",
    tags=["Evolution WhatsApp Instances"]
)
app.include_router(
    tenant_router,
    prefix="/api/v1",
    tags=["Tenants"]
)
app.include_router(
    global_notification_recipients_router,
    prefix="/api/v1",
    tags=["Global Notification Recipients"]
)
app.include_router(
    conversation_history_router,
    prefix="/api/v1",
    tags=["Conversation History"]
)
app.include_router(
    follow_up_queue_router,
    prefix="/api/v1",
    tags=["Follow-up Queue"]
)
app.include_router(
    follow_up_queue_global_router,
    prefix="/api/v1",
    tags=["Follow-up Queue"]
)
app.include_router(
    prompt_manager_router,
    prefix="/api/v1"
)
app.include_router(
    system_prompts_router,
    prefix="/api/v1"
)
app.include_router(
    knowledge_base_router,
    prefix="/api/v1"
)
app.include_router(
    client_auth_router,
    prefix="/api/v1"
)
app.include_router(
    tenant_users_router,
    prefix="/api/v1"
)
app.include_router(
    portal_settings_router,
    prefix="/api/v1"
)
app.include_router(
    billing_plans_router,
    prefix="/api/v1"
)
app.include_router(
    billing_admin_subscription_router,
    prefix="/api/v1"
)
app.include_router(
    billing_client_router,
    prefix="/api/v1"
)
app.include_router(
    asaas_webhook_router,
    prefix="/api/v1"
)
app.include_router(
    client_whatsapp_qr_router,
    prefix="/api/v1"
)
app.include_router(
    client_whatsapp_official_router,
    prefix="/api/v1"
)
app.include_router(whatsapp_templates_client_router, prefix="/api/v1")
app.include_router(whatsapp_templates_admin_router, prefix="/api/v1")
app.include_router(whatsapp_template_suggestions_admin_router, prefix="/api/v1")
app.include_router(
    whatsapp_meta_router,
    prefix="/api/v1",
    tags=["Webhooks WhatsApp"]
)
app.include_router(
    conversation_control_admin_router,
    prefix="/api/v1"
)
app.include_router(
    conversation_control_client_router,
    prefix="/api/v1"
)


# D1: confirmação de presença (links do e-mail + configuração admin)
app.include_router(presence_public_router, prefix="/api/v1")
app.include_router(presence_admin_router, prefix="/api/v1")
app.include_router(appointment_confirmation_client_router, prefix="/api/v1")  # EDI-141
app.include_router(appointment_confirmation_admin_router, prefix="/api/v1")
app.include_router(waitlist_public_router, prefix="/api/v1")  # D2
app.include_router(waitlist_admin_router, prefix="/api/v1")
app.include_router(recovery_admin_router, prefix="/api/v1")  # D3
app.include_router(return_admin_router, prefix="/api/v1")  # D4
app.include_router(results_client_router, prefix="/api/v1")  # D5
app.include_router(results_admin_router, prefix="/api/v1")


# Acopla todas as rotas centralizadas do roteador v1
app.include_router(api_router, prefix=settings.API_V1_STR)


@app.on_event("startup")
def seed_node_type_prompts() -> None:
    """Semeia o mínimo que o banco precisa ter, uma vez por subida do processo.

    EDI-42: prompt padrão de chitchat e cópia do institutional para tenants já
    configurados. EDI-43: um prompt semente por node_type e um guardrail global,
    ambos a partir dos arquivos .md do projeto.

    Os .md deixaram de ser fonte de runtime (o agente lê só do banco) e passaram
    a ser fonte de SEED. É o que permite o runtime ler exclusivamente do banco:
    como o seed garante o mínimo, o que a tela mostra passa a ser exatamente o
    que o agente recebe.

    IMPORTANTE: o conteúdo é gravado CRU, com o placeholder "{guardrails}"
    intacto (nenhum .format() aqui). Se o texto fosse renderizado no seed, os
    guardrails congelariam no conteúdo e deixariam de ser injetados a cada
    atendimento — que é justamente o mecanismo que permite ao admin editar um
    guardrail e ver o efeito sem reeditar todos os prompts.

    Idempotente: seed_missing_node_prompts() só cria o que ainda não existe e
    nunca sobrescreve edição do admin. O try/except impede que uma falha de banco
    no boot derrube a subida da API — mesmo padrão das demais inicializações.
    """
    try:
        repository = PromptManagerRepository(get_db_connection)
        repository.seed_missing_node_prompts(
            chitchat_default_titulo="Chitchat - Padrão",
            chitchat_default_conteudo=CHITCHAT_PROMPT_PATH.read_text(encoding="utf-8"),
            node_prompt_seeds={
                "operational": {
                    "titulo": "Operacional - Padrão",
                    "conteudo": PROMPT_PATH.read_text(encoding="utf-8"),
                },
                "institutional": {
                    "titulo": "Institucional - Padrão",
                    "conteudo": INSTITUTIONAL_PROMPT_PATH.read_text(encoding="utf-8"),
                },
                "chitchat": {
                    "titulo": "Chitchat - Padrão",
                    "conteudo": CHITCHAT_PROMPT_PATH.read_text(encoding="utf-8"),
                },
            },
            global_guardrail_seed={
                "titulo": "Guardrails da Plataforma",
                "conteudo": GUARDRAIL_PATH.read_text(encoding="utf-8"),
            },
        )
    except Exception as e:
        print(f"⚠️ Alerta: Falha ao rodar o seed de prompts por node_type: {e}")


@app.on_event("startup")
async def start_observability_background_task() -> None:
    """Precisa ser `async def`: é o único jeito do Starlette rodar o handler
    diretamente no event loop do uvicorn (handler síncrono roda em threadpool,
    sem acesso a esse loop). Só aqui `LogService.start()` consegue criar a task
    de flush no loop que realmente vai executá-la — ver start_observability_flush().
    """
    start_observability_flush()


@app.on_event("startup")
async def start_presence_confirmation_worker() -> None:
    """D1: robô de confirmação de presença em loop dentro da API (ver
    modules/presence_confirmation/composition.py). `async def` pelo mesmo motivo da
    task de observabilidade: precisa do event loop do uvicorn."""
    try:
        start_presence_worker()
    except Exception as e:
        print(f"⚠️ Alerta: Falha ao iniciar o robô de confirmação de presença: {e}")
    try:
        register_button_handler()  # EDI-141: cliques Confirmar / Remarcar / Cancelar
    except Exception as e:
        print(f"⚠️ Alerta: Falha ao registrar os botões da confirmação de agendamento: {e}")


@app.on_event("shutdown")
def shutdown_application() -> None:
    """Shutdown observability on application shutdown."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # If loop is running, schedule shutdown as a task
            asyncio.ensure_future(shutdown_observability())
        else:
            # If loop is not running, run it directly
            loop.run_until_complete(shutdown_observability())
    except Exception as e:
        print(f"⚠️ Erro ao desligar observabilidade: {e}")


# COMENTÁRIO: Lê as variáveis de ambiente com fallback para padrões seguros
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 8000))
if __name__ == "__main__":
    # Roda o servidor localmente na porta 8000 de forma otimizada
    uvicorn.run("app.main:app", host=HOST, port=PORT, reload=True, app_dir=".")