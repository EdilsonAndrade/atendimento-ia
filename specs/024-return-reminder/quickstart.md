# D4 — Lembrete de retorno: guia de teste

Spec e critérios de aceite: doc "Specs de agenda e follow-up – Connect", seção D4.
Depende da D1 a D3 (a branch sai de `feat/d3-recuperacao-leads`).

```bash
API=https://api.interasisai.com.br      # ou http://localhost:8000
KEY=<ADMIN_API_KEY>
TENANT=1234
```

## 0. Antes de testar

- A migration `0021_return_reminder` roda sozinha na subida.
- O ciclo roda no mesmo loop do robô da D1 (a cada 10 min). O lembrete sai a partir das **10 h** do dia do
  retorno (fuso do tenant) e, se o robô ficou parado, até 2 dias depois. Entre 21 h e 8 h nada sai.
- Conta a partir do último atendimento que já passou com status `agendado` ou `confirmado`.
- Meta oficial fora da janela de 24 h: só com template (3 variáveis: nome, data, hora do atendimento de origem).

## 1. Ligar e cadastrar os serviços

```bash
curl -s -X PUT "$API/api/v1/tenants/$TENANT/return-settings" \
  -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"enabled": true, "services": [{"servico": "Limpeza", "interval_days": 180},
                                     {"servico": "Corte", "interval_days": 30}]}'
```

`services` substitui a lista inteira. Esperado: `interval_days` fora de 1–730 ou serviço repetido → 422.
Consulta: `GET .../return-settings`. Desligar: `{"enabled": false}`.

## 2. Simular um atendimento que já passou

1. Agende pelo WhatsApp de teste um "Limpeza" (qualquer data) e confira a linha em `booking_records`.
2. Leve o atendimento para 180 dias atrás (só na tabela local):

```sql
UPDATE booking_records
SET start_at = now() - interval '180 days', end_at = now() - interval '180 days' + interval '1 hour',
    status = 'confirmado'
WHERE id = <id>;
```

## 3. Rodar o ciclo (depois das 10 h)

```bash
curl -s -X POST "$API/api/v1/return/run-cycle" -H "X-Admin-Key: $KEY"
```

Esperado: `{"sent": 1, ...}` e no WhatsApp: "Olá, <nome>! Já está na hora de voltar na <empresa> para Limpeza.
Quer que eu veja os horários disponíveis para você? ...". Rodar de novo: `sent: 0`.

```sql
SELECT booking_id, servico, due_date, status, channel, reason FROM return_reminders ORDER BY id DESC LIMIT 5;
```

Responda "quero, tem quinta de manhã?": o agente consulta a agenda real e segue o agendamento normal.

## 4. Quando não sai

Repita o passo 2 com outro atendimento e, antes do ciclo:
- cliente com outro horário futuro → `status = pulado`, `reason = 'cliente já tem horário marcado'`;
- cliente na fila de espera (D2) → `cliente está na fila de espera`;
- cliente que já voltou depois para o mesmo serviço → `cliente já voltou para o mesmo serviço`;
- opt-out → `opt-out`;
- atendimento `cancelado`, `remarcado` ou `nao_confirmou` → nenhuma linha em `return_reminders`.

## 5. Sem telefone (agendamento do site)

Atendimento só com e-mail: chega o e-mail "Hora de voltar: Limpeza" com o link do chat do site
(`site_chat_url` das configurações de presença da D1).

## 6. Testes automáticos

```bash
pytest tests/unit -q
pytest tests/unit/test_return_reminder.py -q
```
