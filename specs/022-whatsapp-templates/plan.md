# Plano — EDI-140 Templates do WhatsApp Oficial

**Branch**: `edilsonaandrade/edi-140-templates-de-mensagem-do-whatsapp` (backend e web)
**Spec**: [spec.md](./spec.md) · [research.md](./research.md) · [data-model.md](./data-model.md) ·
[contracts/api.md](./contracts/api.md) · [quickstart.md](./quickstart.md)

## Technical Context

- Backend: Python 3.13, FastAPI, psycopg 3, httpx, Alembic, pytest (`.venv`).
- Web: Next.js 16, next-intl (pt-BR/en/es), Jest + Testing Library.
- Integração: WhatsApp Cloud API (Graph API, versão em `MetaAppConfig.graph_api_version`).
- Reaproveita: conexão oficial (`tenant_whatsapp_connections`, EDI-133), webhook Meta,
  histórico (`conversation_messages` via `ConversationGuardUseCase`, EDI-134), fluxo da IA
  (`processar_mensagem_e_responder`).

## Constitution Check

- I. Multi-tenant: portal usa `tenant_id` do token; admin por `tenant_id` na rota; webhook resolve o
  tenant pelo `message_template_id` salvo / `phone_number_id`. ✅
- II. API-first: telas no repo web, consumindo endpoints versionados. ✅
- III. Clean Architecture: módulo `modules/whatsapp_templates/` (domain/application/infrastructure);
  gateway Meta continua em `whatsapp_official` e ganha métodos novos. ✅
- VI. Testes: unit (domain, use cases com dublês, parser do webhook, endpoints) + testes do web. ✅
- Regra do projeto: textos dos modelos sugeridos em tabela semeada por migration (não no código). ✅

## Backend (agendamento-ia)

Módulo novo `modules/whatsapp_templates/`:

- **domain**
  - `template.py`: `MessageTemplate`, `TemplateButton`, status, `validate_new_template()` (nome
    `^[a-z0-9_]{1,512}$`, variáveis `{{n}}` em sequência começando em 1, exemplo para cada variável,
    corpo ≤ 1024, até 3 botões QUICK_REPLY de até 25 caracteres, categoria UTILITY|MARKETING).
  - `webhook.py`: `extract_template_status_updates(payload)` e `extract_button_replies(payload)`
    (tipos `button` e `interactive.button_reply`).
- **application**
  - `ports.py`: `TemplateRepository`, `TemplateSuggestionRepository`, `MetaTemplateGateway`,
    `ConnectionProvider` (devolve waba_id, phone_number_id e token do tenant).
  - `templates.py`: `WhatsAppTemplatesUseCase` — `list` (sincroniza com a Meta e faz upsert local;
    se a Meta falhar devolve o cache com `synced=false`), `create`, `delete`, `apply_status_update`.
  - `send_template.py`: `SendTemplateUseCase.execute(tenant_id, to, template_name, language, params,
    button_payloads=None)` — exige template aprovado no cache, envia e registra no histórico.
  - `button_replies.py`: `ButtonReplyRouter` — lista de handlers registráveis
    (`handle(tenant_id, reply) -> bool`); nenhum assume → segue para a IA. Ponto de extensão do EDI-141.
- **infrastructure**: `postgres_template_repository.py`, `postgres_template_suggestion_repository.py`,
  `official_connection_provider.py` (usa o repositório/cipher do EDI-133).
- **gateway Meta** (`meta_graph_gateway.py` + port): `list_templates`, `create_template`,
  `delete_template`; `send_template` passa a aceitar `components` (parâmetros do corpo e payload dos botões).
- **histórico**: `ConversationGuardUseCase.record_template_message()` grava `role=ai`,
  `source=template`, `pending=True` (vira contexto da IA quando o contato responder; não conta no
  anti-loop nem dispara pausa humana).
- **webhook** (`whatsapp_meta.py`): campo `message_template_status_update` → `apply_status_update`;
  cliques → dedup por id → `ButtonReplyRouter` → senão `processar_mensagem_e_responder` com o texto
  do botão (o próprio fluxo grava a mensagem do lead no histórico).
- **migration** `0021_whatsapp_templates`: `whatsapp_message_templates` e
  `whatsapp_template_suggestions` (3 modelos em pt_BR).
- **interface**: `app/schemas/whatsapp_templates.py`; routers portal
  (`/client/whatsapp-official/templates`, `/client/whatsapp-official/template-suggestions`) e admin
  (`/tenants/{tenant_id}/whatsapp-templates`, `/whatsapp-template-suggestions`).

## Front (interasisai-web)

- `src/services/whatsappTemplates.ts`: tipos + chamadas do portal e do admin.
- Componente compartilhado `WhatsAppTemplatesManager` (lista com status/motivo, formulário com
  modelo sugerido, variáveis detectadas → campos de exemplo, botões, apagar com confirmação), recebendo
  um "client" (portal ou admin) por props.
- Portal: painel abaixo do `PortalOfficialWhatsAppPanel` (só aparece conectado); allowlist em
  `clientPortalSession.ts` (GET/POST templates, DELETE `templates/{name}`, GET template-suggestions).
- Admin: card no `TenantDetails`; proxies `api/admin/tenants/[tenantId]/whatsapp-templates/[[...rest]]`
  e `api/admin/whatsapp-template-suggestions`.
- i18n: `whatsappTemplates` em `portal.json` e `admin` (pt-BR/en/es) + teste de paridade.

## Configuração manual (Meta)

- No app da Meta: Webhooks → WhatsApp Business Account → assinar `message_template_status_update`
  (os campos `messages` e `smb_message_echoes` já estão assinados).
