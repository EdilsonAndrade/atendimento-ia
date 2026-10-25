# Feature Specification: Portal do cliente (Fase 2) — Conectar WhatsApp Oficial (Meta)

**Feature Branch**: `edilsonaandrade/edi-133-portal-do-cliente-fase-2-conectar-whatsapp-oficial-via-meta`
**Created**: 2026-10-25
**Status**: Draft
**Input**: Ticket Linear EDI-133 (InterasisAI), contratos no EDI-131. O cliente conecta o WhatsApp Oficial (Cloud API) pela janela da Meta (Embedded Signup) a partir do portal; envio e recebimento direto na Graph API, sem Evolution.

## Decisões (2026-10-25)

- **Coexistência**: o cliente escolhe entre o número que já usa no app WhatsApp Business (continua usando app + WhatsApp Web) ou um número novo só para API.
- **Templates fora da janela de 24h**: ticket separado. Hoje não há envio ativo automático (a fila de follow-up é manual), então nada é desligado.
- **QR + Oficial ao mesmo tempo**: a IA responde pelo canal por onde a mensagem chegou.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Cliente conecta o WhatsApp Oficial (Priority: P1)

**Acceptance Scenarios**:

1. **Given** o cliente logado sem conexão oficial, **When** conclui a janela da Meta, **Then** o front envia `code` + `waba_id` + `phone_number_id` + `onboarding_type` e o status fica `connected` com número e nome exibido.
2. **Given** `onboarding_type = cloud_api`, **Then** o backend registra o número (`/register` com PIN gerado); **Given** `coexistence`, **Then** não registra (o número já está ativo no app).
3. **Given** `code` inválido/expirado, **Then** `400`; Meta fora do ar, **Then** `502`; tenant já conectado, **Then** `409`; número já conectado em outro tenant, **Then** `409`.

### User Story 2 - IA responde mensagens do número oficial (Priority: P1)

1. **Given** uma mensagem de texto no número oficial, **When** a Meta chama o webhook com assinatura válida, **Then** a IA responde pela Graph API com o mesmo histórico/limites do fluxo Evolution.
2. **Given** assinatura `X-Hub-Signature-256` inválida, **Then** `401` e nada é processado.
3. **Given** o mesmo `message.id` reentregue, **Then** é ignorado.

### User Story 3 - Teste e desconexão (Priority: P2)

1. **Given** conectado, **When** "Enviar mensagem de teste" para um número, **Then** envia o template `hello_world` (`202`).
2. **Given** conectado, **When** "Desconectar", **Then** cancela a assinatura do webhook, (número novo) faz `deregister`, apaga o token → `204`. Com coexistência o app do celular continua funcionando e o QR pode ser usado de novo.

### Edge Cases

- Token da Meta sempre criptografado (Fernet, `TOKEN_ENCRYPTION_KEY`); nunca volta ao front.
- `tenant_id` sempre do JWT do portal.
- Eventos `statuses`, `smb_message_echoes` e mensagens não-texto: ignorados (pausa humana fica no EDI-134).

## Requirements *(mandatory)*

- **FR-001**: Tabela `tenant_whatsapp_connections` (migration `0014_wa_official_conn`), 1 por tenant, `phone_number_id` único.
- **FR-002**: Endpoints `/client/whatsapp-official/{config,status,connect,test-message}` e `DELETE /client/whatsapp-official`.
- **FR-003**: Webhook `GET|POST /webhook/whatsapp/meta` (verify token + assinatura HMAC com `META_APP_SECRET`).
- **FR-004**: `processar_mensagem_e_responder` passa a receber o canal de resposta (Evolution padrão, Meta Cloud).
- **FR-005**: Front: wizard no portal (antes de começar → escolher tipo → janela da Meta → finalizando → pronto/erro), i18n pt-BR/en/es.

## Assumptions

- Enquanto o App Review não for aprovado, só administradores/testadores do app InterasisAI conseguem concluir o Embedded Signup (teste com a WABA do Edilson).
