# EDI-134 — Pausa humana, anti-loop, opt-out e histórico externo

Branch: `edilsonaandrade/edi-134-historico-de-mensagens-externas-redrivecelular-anti-loop`

## Problema
O webhook descartava toda mensagem `fromMe`: a IA continuava respondendo mesmo com um humano
digitando pelo celular, conversava em loop com outros robôs e não sabia o que disparos externos
(Redrive) tinham dito.

## Comportamento
| Situação | O que acontece |
|---|---|
| Humano responde pelo celular (Evolution `source` = android/ios/desktop, ou eco `smb_message_echoes` da Meta) | Contato pausado (`human_takeover`) por `human_takeover_pause_minutes` (30), renovado a cada mensagem humana. Texto vira contexto da IA. |
| Lead escreve durante a pausa humana | Mensagem retida. Se nenhum humano responder em `human_takeover_grace_minutes` (5), a IA reassume com todo o histórico. |
| Disparo externo (`source` = web/unknown e não é eco da IA) | Com `save_external_messages` ligado, vira contexto da IA. Desligado, ignorado. |
| IA já mandou ≥ `auto_reply_max_count` (5) respostas em `auto_reply_window_minutes` (10) | Contato pausado (`anti_loop`) por `auto_reply_pause_hours` (12) + e-mail aos destinatários do tenant e globais. |
| Lead manda "sair", "parar", "stop", "não quero mais receber"... (mensagem inteira) | `opt_out` indefinido; IA não responde mais. |

Limitação conhecida: mensagens digitadas no **WhatsApp Web** têm o mesmo formato de id dos
disparos via API (`web`) e são tratadas como externas (não pausam). A retomada pelo grace roda
em memória: um restart do backend durante o grace descarta a retomada agendada (a próxima mensagem
do lead agenda outra, e as mensagens retidas continuam como contexto).

## Banco — `0015_conv_control`
- `tenants`: `save_external_messages`, `auto_reply_max_count`, `auto_reply_window_minutes`,
  `auto_reply_pause_hours`, `human_takeover_pause_minutes`, `human_takeover_grace_minutes`.
- `paused_contacts` (PK `tenant_id + phone`): `reason` (`human_takeover`|`anti_loop`|`opt_out`),
  `paused_until` (NULL = indefinido), `created_at`, `updated_at`.
- `conversation_messages.source` (`lead`|`ai`|`external`|`human`) e `pending_context`.

## Endpoints
Admin (`X-Admin-Key`, via `/api/admin/tenants/{id}/...` no Next):
- `GET/PATCH /api/v1/tenants/{tenant_id}/conversation-settings` — 404 tenant, 422 fora do intervalo.
- `GET /api/v1/tenants/{tenant_id}/paused-contacts` — só pausas ativas.
- `DELETE /api/v1/tenants/{tenant_id}/paused-contacts/{phone}` — 204; 404 se não estiver pausado.

Portal do cliente (Bearer):
- `GET /api/v1/client/conversation-settings` — inclui `editable_fields`.
- `PATCH /api/v1/client/conversation-settings` — só `human_takeover_*`; outro campo → 403.

Histórico: `GET /conversation-history` passa a devolver `source` em cada mensagem.

## Configuração Meta (canal oficial)
Assinar o campo `smb_message_echoes` no webhook do app para a pausa humana funcionar na coexistência.
