# Data Model: Cartão da Meta (EDI-161)

Migration `0025_wa_payment_status` (22 caracteres), depois de `0024_past_booking_reply`.

## `whatsapp_sent_messages` (nova)

| Coluna | Tipo | Regra |
|---|---|---|
| `meta_message_id` | text PK | id devolvido pela Meta |
| `tenant_id` | varchar(50) | FK `tenants` ON DELETE CASCADE |
| `waba_id` | text | conta usada no envio |
| `kind` | text | `template`, `text`, `interactive` |
| `origin_type` | text NULL | `presence_booking` ou NULL |
| `origin_id` | bigint NULL | id do agendamento |
| `origin_attempt` | int NULL | número do pedido (`confirmation_requests_sent`) |
| `origin_start_at` | timestamptz NULL | horário do agendamento no envio (remarcou = recusa antiga não vale) |
| `conversation_message_id` | int NULL | linha do histórico |
| `sent_at` | timestamptz | |
| `delivered_at` | timestamptz NULL | |
| `billable` | boolean NULL | NULL = a Meta ainda não informou |
| `payment_failed_at` | timestamptz NULL | |
| `failure_handled_at` | timestamptz NULL | todos os efeitos aplicados |

Sem telefone nem texto. Índice `(tenant_id, waba_id, sent_at)`. Linhas com mais de 90 dias saem no expurgo já existente.

## `whatsapp_payment_failures` (nova)

| Coluna | Tipo | Regra |
|---|---|---|
| `id` | bigserial PK | |
| `tenant_id` | varchar(50) | FK `tenants` ON DELETE CASCADE |
| `waba_id` | text | |
| `meta_message_id` | text NULL UNIQUE | NULL quando a Meta recusa na hora do envio |
| `failed_at` | timestamptz | |
| `resolved_at` | timestamptz NULL | preenchido por entrega cobrada posterior |

`last_payment_failure_at` = maior `failed_at` com `resolved_at IS NULL`, do tenant **e** da conta atual.
Resolver: fecha recusas com `failed_at < sent_at` da mensagem entregue e cobrada.

## Colunas novas

- `tenant_whatsapp_connections.business_id text NULL` **(BID)**
- `conversation_messages.delivery_status text NULL` CHECK `payment_failed`. Recusada: recebe o valor e `pending_context = false`, para a IA não supor que o contato leu.
- `booking_records.refused_requests integer[] NOT NULL DEFAULT '{}'`: números dos pedidos recusados.

## Regras do agendamento

- **Recebidos** = `confirmation_requests_sent - cardinality(refused_requests)`.
- API: `sent` só com recebidos > 0; senão `scheduled`. O painel de resultados usa a mesma conta.
- `expire` ("não confirmou") exige recebidos > 0.
- Marcar recusa (idempotente): só se `status = agendado`, `start_at = origin_start_at` e o número ainda não estiver na lista. Se for o último pedido, exige `last_request_channel = whatsapp`.
- Ação nova `email_fallback`: último pedido recusado, canal `whatsapp`, há e-mail, antes do prazo e fora do silêncio. Um lembrete já vencido tem prioridade.
- Claim atômico do e-mail: tira o número da lista e muda o canal para `email` no mesmo UPDATE; falha no envio desfaz.
- Horário novo no Google zera `refused_requests` junto com os contadores.

## Estados da mensagem

`aceita` → `entregue` ou `recusada por pagamento`. `recusada` é final: status atrasado não a desfaz.
