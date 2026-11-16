# D1 — Confirmação de presença: guia de teste

Spec e critérios de aceite: doc "Specs de agenda e follow-up – Connect", seção D1.

Variáveis usadas abaixo:

```bash
API=https://api.interasisai.com.br      # ou http://localhost:8000
KEY=<ADMIN_API_KEY>
TENANT=1234
```

## 0. Antes de testar

- A migration `0018_presence_confirm` roda sozinha na subida (docker-entrypoint).
- `.env`: `PRESENCE_LINK_SECRET` (32+ caracteres; vazio usa `CLIENT_JWT_SECRET`) e SMTP configurado.
- Teste em horário comercial: entre 21h e 8h o robô não envia nada (regra da spec).
- Só agendamentos criados DEPOIS do deploy entram na tabela local `booking_records`.

## 1. Ligar a confirmação no tenant

```bash
curl -s -X PUT "$API/api/v1/tenants/$TENANT/presence-settings" \
  -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"enabled": true, "lead_hours": 2, "retry_hours": 1, "deadline_hours": 1,
       "site_chat_url": "https://www.interasisai.com.br"}'
```

`lead_hours: 2` encurta o teste (o padrão de produção é 24). Para voltar ao padrão:
`{"lead_hours": 24, "retry_hours": 4, "deadline_hours": 3}`. Desligar: `{"enabled": false}`.
Meta oficial fora da janela de 24 h: `"meta_template_name": "<template aprovado>"`
(corpo com 3 variáveis: nome, data, hora).

## 2. Agendar e conferir o registro local

1. No WhatsApp do tenant, agende um horário para daqui a **2h10** (antecedência >= `lead_hours`).
2. Confira:

```sql
SELECT id, google_event_id, start_at, cliente_nome, cliente_telefone, cliente_email, channel,
       status, confirmation_requests_sent, last_request_at, last_request_channel,
       rescheduled_from_event_id, rescheduled_to_event_id
FROM booking_records WHERE tenant_id = '1234' ORDER BY id DESC LIMIT 10;
```

Esperado: uma linha `agendado`, `channel = whatsapp`, telefone e id do evento do Google.

## 3. Forçar um ciclo do robô (sem esperar 10 min)

Opção A (endpoint admin):

```bash
curl -s -X POST "$API/api/v1/presence/run-cycle" -H "X-Admin-Key: $KEY"
```

Opção B (no servidor): `docker exec chatatendimento-api python -m workers.presence_confirmation`

A resposta mostra quantos pedidos saíram por canal: `{"whatsapp": 1, "email": 0, ...}`.
Para não esperar até o horário do 1º pedido, adiante o horário só na tabela local
(o evento do Google não muda; `created_at` antigo mantém o agendamento elegível):

```sql
UPDATE booking_records SET start_at = now() + interval '1 hour 50 minutes',
       end_at = now() + interval '2 hours 50 minutes', created_at = now() - interval '1 day'
WHERE id = <id>;
```

Esperado: chega o pedido no WhatsApp; `confirmation_requests_sent = 1`, `last_request_channel = whatsapp`.
Rodar o ciclo de novo NÃO manda outra mensagem (idempotência).

## 4. Respostas no WhatsApp

- "sim" → agente agradece; `status = confirmado`.
- "cancela" → agente cancela no Google (com e-mail de cancelamento do convite); `status = cancelado`.
- "quero mudar pra sexta" → agente remarca; antigo `remarcado` com `rescheduled_to_event_id`,
  novo com `rescheduled_from_event_id`.

## 5. Segunda tentativa e "não confirmou"

```sql
-- 2ª tentativa: simula que o 1º pedido saiu há 2 h
UPDATE booking_records SET last_request_at = now() - interval '2 hours' WHERE id = <id>;
```

Rodar o ciclo → chega o texto de reforço; `confirmation_requests_sent = 2`.

```sql
-- prazo: horário a 30 min (dentro de deadline_hours = 1)
UPDATE booking_records SET start_at = now() + interval '30 minutes' WHERE id = <id>;
```

Rodar o ciclo → `status = nao_confirmou` e e-mail para os destinatários de notificação do tenant
(nome, horário, telefone). Rodar de novo não repete o e-mail.

## 6. E-mail com links (cliente sem telefone)

```sql
UPDATE booking_records SET cliente_telefone = NULL, confirmation_requests_sent = 0,
       last_request_at = NULL, last_request_channel = NULL, status = 'agendado',
       start_at = now() + interval '1 hour 50 minutes', created_at = now() - interval '1 day'
WHERE id = <id>;
```

Rodar o ciclo → e-mail com 3 links. Abrir um link (GET) só mostra o horário e um botão:
nada muda até a pessoa clicar (filtros de e-mail que abrem links sozinhos não confirmam nem cancelam).
- **Confirmo** → abrir o link várias vezes não muda o status; clicar em "Confirmar presença":
  página "Presença confirmada", `status = confirmado`. Clicar de novo: "Link já utilizado".
- **Cancelar** (em outro agendamento) → clicar em "Cancelar agendamento": some do Google; `status = cancelado`.
- **Remarcar**: redireciona para `site_chat_url`; o link continua valendo.
- Token alterado: "Link inválido". Depois do horário: "Link expirado".

## 7. Casos em que nada é enviado

- Tenant com `enabled = false`.
- Contato que mandou "parar" no WhatsApp (opt-out): `last_request_channel = none`.
- Agendamento criado com menos antecedência que `lead_hours`.
- Sem WhatsApp e sem e-mail: `last_request_channel = none`, não tenta de novo e não vira `nao_confirmou`.
- Falha temporária de envio (SMTP fora, Evolution fora do ar): não esgota; o ciclo seguinte tenta de novo
  (`retry_later` na resposta do run-cycle).

## 8. Testes automatizados

```bash
pytest tests/unit -v
pytest tests/unit/test_presence_confirmation.py -v
```
