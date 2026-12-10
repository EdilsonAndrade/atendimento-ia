# D3 — Recuperação de quem não agendou: guia de teste

Spec e critérios de aceite: doc "Specs de agenda e follow-up – Connect", seção D3.
Depende da D1 e da D2 (a branch sai de `feat/d2-fila-espera`).

```bash
API=https://api.interasisai.com.br      # ou http://localhost:8000
KEY=<ADMIN_API_KEY>
TENANT=1234
```

## 0. Antes de testar

- A migration `0020_lead_recovery` roda sozinha na subida.
- O ciclo roda no mesmo loop do robô da D1 (a cada 10 min). Entre 21h e 8h nada sai.
- Só conversas de **WhatsApp** com outcome `pensando`/`sem_resposta` e rascunho na `follow_up_queue`.
- Meta oficial: fora da janela de 24 h só com template (1 variável: nome). Sem template a entrada é encerrada com o motivo.

## 1. Ligar no tenant (horas curtas para o teste)

```bash
curl -s -X PUT "$API/api/v1/tenants/$TENANT/recovery-settings" \
  -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"enabled": true, "mode": "automatico", "first_attempt_hours": 1, "second_attempt_hours": 2}'
```

Produção: `{"first_attempt_hours": 24, "second_attempt_hours": 72}`. Modo padrão: `"aprovacao"`.
Meta: `"meta_template_name": "<template aprovado>"`. Esperado: `second_attempt_hours` menor ou igual
a `first_attempt_hours` devolve 422.

## 2. Gerar uma entrada

1. Do WhatsApp de teste, pergunte sobre um serviço e pare de responder sem agendar.
2. Espere a sessão expirar (fechamento de sessão) e confira:

```sql
SELECT id, base_thread_id, outcome, status, attempts, last_attempt_at, closed_reason, draft_message, created_at
FROM follow_up_queue WHERE tenant_id = '1234' ORDER BY id DESC LIMIT 5;
```

Esperado: `outcome` `pensando` ou `sem_resposta`, `status = pendente`, rascunho preenchido.
Para não esperar, adiante a última mensagem do cliente:

```sql
UPDATE conversation_messages SET created_at = created_at - interval '1 hour 5 minutes'
WHERE base_thread_id = '1234:<telefone>';
UPDATE follow_up_queue SET created_at = created_at - interval '1 hour 5 minutes' WHERE id = <id>;
```

## 3. Tentativa 1 e 2 (modo automático)

```bash
curl -s -X POST "$API/api/v1/recovery/run-cycle" -H "X-Admin-Key: $KEY"
```

Esperado: `{"first_sent": 1, ...}`; o WhatsApp recebe o rascunho; a linha fica `enviado`, `attempts = 1`.
Rodar de novo não reenvia. Depois de mais 1 h (ou adiantando as datas de novo), outro ciclo manda a
tentativa 2: "Oi, <nome>! Ainda posso te ajudar a marcar um horário? É só responder esta mensagem."
(`attempts = 2`). Nada mais sai depois disso.

## 4. Modo aprovação

1. `PUT .../recovery-settings` com `{"mode": "aprovacao"}`; gere outra entrada (passo 2).
2. Rode o ciclo: nada sai.
3. Aprove pelo PATCH que já existe:

```bash
curl -s -X PATCH "$API/api/v1/tenants/$TENANT/follow-up-queue/<id>" \
  -H "Content-Type: application/json" -d '{"status": "aprovado"}'
```

4. Rode o ciclo: a tentativa 1 sai. A aprovação vale também para a tentativa 2.

## 5. Paradas

Repita o passo 2 e, antes da tentativa 2:
- responda qualquer coisa no WhatsApp → `encerrado`, `closed_reason = 'cliente respondeu'`;
- ou agende um horário → `cliente agendou`;
- ou entre na fila de espera → `cliente entrou na fila de espera`;
- ou mande "parar" (opt-out) → `status = opt_out`;
- ou assuma a conversa pelo celular (pausa humana) → `conversa pausada`.

Tenant desligado (`{"enabled": false}`): nada sai e nada é encerrado.

## 6. Preço

Edite o rascunho para citar valor e aprove:

```bash
curl -s -X PATCH "$API/api/v1/tenants/$TENANT/follow-up-queue/<id>" \
  -H "Content-Type: application/json" -d '{"status": "aprovado", "draft_message": "O corte sai por R$ 50!"}'
```

Esperado: o cliente recebe o texto padrão ("Oi, <nome>! Vi que você conversou com a gente e não chegou
a marcar um horário..."), nunca o valor. Desconto só passa se o rascunho trouxer o texto da oferta vigente do tenant.

## 7. Resposta do cliente

Responda "quero sim, tem horário amanhã?" à mensagem de recuperação: o agente entende a continuação
(a mensagem entra no histórico com `source = 'recovery'`) e segue o fluxo normal de agendamento.

```sql
SELECT role, source, content, created_at FROM conversation_messages
WHERE base_thread_id = '1234:<telefone>' ORDER BY id DESC LIMIT 5;
```

## 8. Testes automáticos

```bash
pytest tests/unit -q
pytest tests/unit/test_lead_recovery.py -q
```
