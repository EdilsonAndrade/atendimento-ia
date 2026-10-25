# Feature Specification: Portal do cliente (Fase 1) — login + Conectar WhatsApp (QR)

**Feature Branch**: `edilsonaandrade/edi-131-portal-do-cliente-fase-1-login-menu-conectar-whatsapp-qr`
**Created**: 2026-10-25
**Status**: Draft
**Input**: Ticket Linear EDI-131 (InterasisAI). Cliente (tenant) acessa um portal próprio com usuário e senha fornecidos pelo admin e conecta o WhatsApp do negócio via QR (Evolution) por um único menu. WhatsApp Oficial (Meta) aparece como "em breve" — Fase 2 no EDI-133.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Admin cria o acesso do cliente (Priority: P1)

No painel admin, na tela do tenant, o admin cadastra nome + e-mail do cliente e recebe uma senha temporária (exibida uma única vez) para repassar. Também lista, ativa/desativa, redefine senha e exclui usuários.

**Independent Test**: Criar usuário para um tenant e conferir a senha temporária retornada e a linha em `tenant_users`.

**Acceptance Scenarios**:

1. **Given** um tenant existente, **When** o admin cria o usuário `dono@clinica.com`, **Then** recebe `temporary_password` e o usuário fica com `must_change_password = true`.
2. **Given** o e-mail já existe (em qualquer tenant), **When** o admin tenta criar, **Then** recebe `409`.
3. **Given** a requisição sem `X-Admin-Key` válida, **When** chamar qualquer rota `/tenants/{id}/users`, **Then** recebe `401` (ou `503` se a chave não estiver configurada no servidor).

### User Story 2 - Cliente faz login e troca a senha temporária (Priority: P1)

**Acceptance Scenarios**:

1. **Given** credenciais corretas, **When** o cliente faz login, **Then** recebe um token e, se `must_change_password`, é levado à troca de senha antes de ver o portal.
2. **Given** a senha errada 5 vezes, **When** tentar de novo, **Then** recebe `423` por 15 minutos.
3. **Given** usuário desativado pelo admin, **When** tentar entrar com a senha certa, **Then** recebe `403`; e um token já emitido deixa de valer.
4. **Given** "esqueci a senha", **When** informar o e-mail, **Then** sempre recebe `202` e, se o e-mail existir, chega um link válido por 1h, de uso único.

### User Story 3 - Cliente conecta o WhatsApp via QR (Priority: P1)

**Acceptance Scenarios**:

1. **Given** o tenant sem instância, **When** clicar em "Conectar WhatsApp", **Then** a instância é criada na Evolution e o QR aparece; o front atualiza o QR a cada 5s até `state = open`.
2. **Given** o tenant já tem instância, **When** abrir o menu, **Then** vê o status (`open` com número conectado, ou `close`/`connecting` com botão para gerar QR).
3. **Given** conectado, **When** clicar em "Desconectar", **Then** a sessão é encerrada na Evolution.
4. **Given** qualquer chamada `/client/*`, **Then** `tenant_id`/instância vêm sempre do token — nunca do front.

### Edge Cases

- Token de outro emissor (ex.: JWT do widget de chat, mesmo `tenant_id`) NÃO pode acessar `/client/*` → segredo e `aud` próprios.
- Troca de senha ou desativação invalida tokens antigos (`token_version`).
- Instância cadastrada no banco mas apagada na Evolution → recriada no `connect`.
- Excluir o tenant remove seus usuários (FK `ON DELETE CASCADE`).

## Requirements *(mandatory)*

- **FR-001**: Tabela `tenant_users` + `tenant_user_password_resets` (migration `0013_tenant_users`).
- **FR-002**: Senha com hash `scrypt` (stdlib, sem dependência nova); política mín. 8 caracteres com letra e número.
- **FR-003**: JWT do portal com `CLIENT_JWT_SECRET`, `aud = "client_portal"`, `sub`, `tenant_id`, `ver`.
- **FR-004**: Rotas de gestão de usuários exigem `X-Admin-Key = ADMIN_API_KEY`, enviada só pelo servidor Next após validar a sessão admin.
- **FR-005**: Rotas `/client/*` bloqueadas com `403` enquanto `must_change_password = true`.
- **FR-006**: Login limitado a 30/min por IP (slowapi; folgado porque o portal chama via servidor Next, IP compartilhado) — a defesa principal é o bloqueio por conta (5 erros → 15 min).
- **FR-007**: Front: rotas `/[locale]/portal/*` com i18n (pt-BR/en/es); token em cookie `httpOnly` e chamadas via proxy Next (`/api/portal/*`) — o JWT nunca fica acessível ao JavaScript.

## Success Criteria

- **SC-001**: Admin cria o acesso e o cliente conecta o WhatsApp sem ajuda técnica.
- **SC-002**: Nenhuma rota `/client/*` retorna dados de outro tenant.

## Assumptions

- Um tenant usa uma instância Evolution no portal (a primeira ativa em `whatsapp_instances`; se não houver, cria com nome derivado do `tenant_id`).
- E-mail de redefinição usa o `SmtpEmailSender` já existente (EDI-63).
