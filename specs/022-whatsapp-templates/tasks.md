# Tasks — EDI-140 Templates do WhatsApp Oficial

Backend: `C:\projects\agendamento-ia` · Web: `C:\projects\interasisai-web` · Testes conforme constituição (VI).

## Phase 1: Setup

- [X] T001 Migration `migrations/versions/0021_whatsapp_templates.py` (down `0020_no_deferred_reply`): tabelas `whatsapp_message_templates` e `whatsapp_template_suggestions` + seed dos 3 modelos (data-model.md)

## Phase 2: Foundational

- [X] T002 [P] Domain `modules/whatsapp_templates/domain/template.py`: `MessageTemplate`, `TemplateButton`, `TemplateSuggestion`, `validate_new_template()`
- [X] T003 [P] Domain `modules/whatsapp_templates/domain/webhook.py`: `extract_template_status_updates()` e `extract_button_replies()`
- [X] T004 Ports `modules/whatsapp_templates/application/ports.py` (repositórios, `MetaTemplateGateway`, `ConnectionProvider`)
- [X] T005 Gateway Meta `modules/whatsapp_official/infrastructure/meta_graph_gateway.py` + port: `list_templates`, `create_template`, `delete_template`, `send_template(..., components=None)`
- [X] T006 [P] Infra `modules/whatsapp_templates/infrastructure/postgres_template_repository.py` (templates + modelos sugeridos)
- [X] T007 [P] Infra `modules/whatsapp_templates/infrastructure/adapters.py` (conexão oficial + histórico) + `modules/whatsapp_templates/composition.py` (fábricas dos use cases)
- [X] T008 [P] Testes unit `tests/unit/test_whatsapp_templates.py` (domínio, use cases, botões, endpoints)

## Phase 3: US1 — Cliente cria template e acompanha aprovação (P1)

- [X] T009 [US1] Use case `modules/whatsapp_templates/application/templates.py` (`list` com sync + fallback cache, `create`, `delete`, `apply_status_update`, `list_suggestions`)
- [X] T010 [US1] Testes com dublês em `tests/unit/test_whatsapp_templates.py`
- [X] T011 [US1] Schemas `app/schemas/whatsapp_templates.py`
- [X] T012 [US1] Router portal `app/api/v1/endpoints/whatsapp_templates.py` (`/client/whatsapp-official/templates`, `/template-suggestions`) + registro em `app/main.py`
- [X] T013 [US1] Webhook `app/api/v1/webhooks/whatsapp_meta.py`: `message_template_status_update` → `apply_status_update`
- [X] T014 [US1] Testes de endpoints e parser de status em `tests/unit/test_whatsapp_templates.py`
- [X] T015 [P] [US1] Web `src/services/whatsappTemplates.ts` (tipos + chamadas portal/admin)
- [X] T016 [US1] Web `src/components/whatsapp-templates/WhatsAppTemplatesManager.tsx` (lista, status, motivo, formulário com modelo sugerido, exemplos por variável, botões, apagar)
- [X] T017 [US1] Web portal: painel em `src/components/portal/ClientPortal.tsx` (só conectado) + allowlist `src/lib/clientPortalSession.ts`
- [X] T018 [US1] Web i18n `src/i18n/locales/{pt-BR,en,es}/portal.json` (`whatsappTemplates`) + testes `WhatsAppTemplatesManager.test.tsx`

## Phase 4: US2 — Admin monta os templates (P1)

- [X] T019 [US2] Router admin no mesmo arquivo (`/tenants/{tenant_id}/whatsapp-templates`, `/whatsapp-template-suggestions`) + testes
- [X] T020 [US2] Web proxies `src/app/api/admin/tenants/[tenantId]/whatsapp-templates/[[...rest]]/route.ts` e `src/app/api/admin/whatsapp-template-suggestions/route.ts`
- [X] T021 [US2] Web card em `src/components/admin/tenants/TenantDetails.tsx` reutilizando o `WhatsAppTemplatesManager` + i18n admin

## Phase 5: US3 — Envio por template (P2)

- [X] T022 [US3] `ConversationGuardUseCase.record_template_message()` em `modules/conversation_control/application/conversation_guard.py`
- [X] T023 [US3] `modules/whatsapp_templates/application/send_template.py` (`SendTemplateUseCase`) + testes

## Phase 6: US4 — Clique em botão (P2)

- [X] T024 [US4] `modules/whatsapp_templates/application/button_replies.py` (`ButtonReplyRouter`, registro de handlers)
- [X] T025 [US4] Webhook: cliques → dedup → router → senão `processar_mensagem_e_responder` com o texto do botão + testes

## Phase 7: Polish

- [X] T026 `pytest tests/unit` (372 ok) e `npx jest` (falhas só as 7 já existentes na main); teste manual pelo Test Guide fica com o usuário

## Dependências

T001 → T006; T002–T005 → T009; T009 → T012–T014, T019, T023; T015 → T016 → T017/T021; T022 → T023; T024 → T025.
MVP: Phases 1–3 (US1). US2 reaproveita tudo da US1.
