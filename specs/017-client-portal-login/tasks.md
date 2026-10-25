# Tasks: Portal do cliente (Fase 1) — EDI-131

**Input**: `/specs/017-client-portal-login/` (spec.md, plan.md, quickstart.md) + front em `interasisai-web/specs/031-portal-cliente/`
**Tests**: unitários com fakes (padrão de `tests/unit/test_update_follow_up_entry_use_case.py`) + jest no front.

## Phase 1: Foundational

- [x] T001 Migration `migrations/versions/0013_tenant_users.py` (`tenant_users`, `tenant_user_password_resets`, FK cascade, e-mail único case-insensitive)
- [x] T002 [P] Domínio: `modules/client_portal/domain/passwords.py` (scrypt, política, senha temporária, token de reset) e `tenant_user.py`
- [x] T003 [P] Ports: `modules/client_portal/application/ports.py`
- [x] T004 Infra: repositórios Postgres, `jwt_client_token.py` (segredo/`aud` próprios, mín. 32 chars), `evolution_gateway.py`
- [x] T005 Dependências FastAPI: `app/core/client_auth.py`, `app/core/admin_api_key.py`

## Phase 2: US1 — Admin cria o acesso (P1)

- [x] T006 [US1] `application/user_admin.py` + `app/api/v1/endpoints/tenant_users.py` (X-Admin-Key)
- [x] T007 [US1] Front: proxy `/api/admin/tenants/[tenantId]/users/[[...rest]]` + `TenantUsersCard` na tela do tenant

## Phase 3: US2 — Login e troca de senha (P1)

- [x] T008 [US2] `application/auth.py` (login com bloqueio, sessão com `token_version`, troca, esqueci/redefinir)
- [x] T009 [US2] `app/api/v1/endpoints/client_auth.py` (+ rate limit slowapi)
- [x] T010 [US2] Front: `/api/portal/session`, proxy `/api/portal/[...path]` (allowlist + cookie httpOnly), páginas `/portal`, `/portal/esqueci-senha`, `/portal/redefinir-senha`, i18n `portal.json`

## Phase 4: US3 — Conectar WhatsApp via QR (P1)

- [x] T011 [US3] `application/whatsapp_qr.py` + `app/api/v1/endpoints/client_whatsapp_qr.py`
- [x] T012 [US3] Front: `PortalWhatsAppQrPanel` (polling 5s) + card "WhatsApp Oficial — em breve"

## Phase 5: Testes e config

- [x] T013 `tests/unit/test_client_portal_auth.py`, `tests/unit/test_client_portal_admin_and_whatsapp.py` (29 testes; suíte unitária completa: 219 passando)
- [x] T014 Front: testes das rotas, paridade i18n, `ClientPortal`, `TenantUsersCard` (26 testes). 9 falhas pré-existentes na `main` (Header, Footer, tenantSchemas, connect-parity, pythonBackend, TenantManagement, ChatWidget) não relacionadas
- [x] T015 `.env.example` (back e front) + `ADMIN_API_KEY` no `docker-compose.yml`
- [ ] T016 Validação manual — pendente pelo usuário (quickstart.md)
