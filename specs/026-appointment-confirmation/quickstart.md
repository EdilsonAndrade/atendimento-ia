# EDI-141 — Confirmação automática de agendamento: guia de teste

```bash
API=http://localhost:8000          # ou https://api.interasisai.com.br
KEY=<ADMIN_API_KEY>
TENANT=<id do tenant de teste>
```

## 0. Antes de testar

- Backend e web na branch `edilsonaandrade/edi-141-confirmacao-automatica-de`.
- A migration `0023_appt_confirmation` roda sozinha na subida (docker-entrypoint).
- Tenant com **WhatsApp Oficial** conectado e um template **aprovado** com botões Confirmar / Remarcar / Cancelar. Use o modelo "Confirmação de consulta" da aba Templates (EDI-140).
- Teste fora do horário de silêncio configurado.

## 1. Migration

```sql
SELECT version_num FROM alembic_version;                       -- 0023_appt_confirmation
SELECT tenant_id, enabled, reminders, no_response_followup_minutes, no_response_deadline_minutes,
       no_response_action, quiet_start_hour, quiet_start_minute, quiet_end_hour, quiet_end_minute
FROM tenant_presence_settings;                                  -- lead/retry/deadline antigos viraram minutos
SELECT count(*) FROM system_prompts WHERE prompt_key IN (
  'presence_instructions_block','presence_button_confirmed','presence_cancel_question','presence_cancel_yes_button',
  'presence_cancel_no_button','presence_button_cancelled','presence_button_kept','presence_cancel_failed',
  'presence_button_already','presence_slot_released','presence_slot_released_email_subject',
  'presence_no_show_released_subject','presence_no_show_released_body');              -- 13
SELECT character_maximum_length FROM information_schema.columns
WHERE table_name = 'booking_records' AND column_name = 'status';                       -- 32
```

## 2. Portal: aba Agenda

1. Abra o portal do cliente e faça login.
2. Clique no menu **Agenda**.
3. Ligue a chave e deixe dois lembretes:
   - lembrete 1: **4 horas**, template `confirmacao_consulta` ({{1}} = Primeiro nome, {{2}} = Nome da empresa, {{3}} = Data e hora);
   - lembrete 2: **3 horas**, sem template.
4. Configure o resto e salve:
   - segundo aviso depois de **20 minutos**;
   - prazo de **2h30** (mínimo para liberar a vaga: a lista de espera só oferece horários a mais de 2h, e o robô roda a cada 10 min);
   - ação **Liberar a vaga**;
   - silêncio das 22:00 às 07:00;
   - instruções "Venha em jejum".
5. Confira os erros. Cada um deve dar mensagem em vermelho e não salvar:
   - dois lembretes com a mesma antecedência;
   - um lembrete de 10 minutos;
   - prazo maior que o menor lembrete;
   - **Liberar a vaga** com prazo de 2 horas;
   - chave ligada sem lembretes.
6. Recarregue a página: os valores voltam iguais.

## 3. Admin

1. Abra o Painel Admin, vá em **Tenants** e entre no tenant.
2. O card "Confirmação automática de agendamento" mostra a mesma configuração e a mesma lista. Edite um campo e confira no portal.

## 4. curl (portal usa o mesmo corpo)

```bash
curl -s "$API/api/v1/tenants/$TENANT/appointment-confirmation/settings" -H "X-Admin-Key: $KEY"

curl -s -X PUT "$API/api/v1/tenants/$TENANT/appointment-confirmation/settings" \
  -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"enabled": true,
       "reminders": [{"offset_minutes": 240, "template_name": "confirmacao_consulta",
                      "template_variables": ["nome", "empresa", "data_hora"]},
                     {"offset_minutes": 180}],
       "no_response_followup_minutes": 20, "no_response_deadline_minutes": 150,
       "no_response_action": "release_slot",
       "quiet_hours": {"start": "22:00", "end": "07:00"},
       "pre_appointment_instructions": "Venha em jejum"}'

# 422: template inexistente ou não aprovado
curl -s -X PUT "$API/api/v1/tenants/$TENANT/appointment-confirmation/settings" \
  -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"reminders": [{"offset_minutes": 240, "template_name": "nao_existe"}]}'

curl -s "$API/api/v1/tenants/$TENANT/appointment-confirmations?from=2026-12-20&to=2026-12-31&status=sent" \
  -H "X-Admin-Key: $KEY"
```

## 5. Lembretes e botões (WhatsApp Oficial)

1. Pela IA (WhatsApp do tenant), agende um horário para daqui a **4h10**.
2. Rode um ciclo do robô, ou espere até 10 min:

   ```bash
   curl -s -X POST "$API/api/v1/presence/run-cycle" -H "X-Admin-Key: $KEY"
   ```

   O lembrete de 4h só sai quando faltarem 4h. Rodar antes disso não envia nada.
3. Chega o template com os 3 botões. Rodar o ciclo de novo **não** reenvia.

   ```sql
   SELECT id, source, status, confirmation_requests_sent, reminders_sent, followup_sent,
          last_request_at, last_request_channel
   FROM booking_records WHERE tenant_id = '<TENANT>' ORDER BY id DESC LIMIT 5;
   ```

4. Teste cada botão, um agendamento por vez:
   - **Confirmar**: chega "Presença confirmada" e o status vira `confirmado`.
   - **Cancelar**: chega a pergunta com "Sim, cancelar" / "Não, manter" e o status vira `cancelamento_solicitado`.
     - "Sim": o evento some do Google Agenda, chega o e-mail de cancelamento (.ics) e o status vira `cancelado`. Com a lista de espera (EDI-142) ligada, o próximo da fila recebe a oferta.
     - "Não": o status vira `confirmado`.
   - **Remarcar**: o status vira `remarcacao_solicitada` e a IA pergunta o novo horário. Depois de remarcar, o antigo fica `remarcado`.

## 6. Sem resposta

1. Agende para daqui a **3h10** e não responda. O lembrete de 4h é pulado porque o agendamento é mais recente.
2. Rode o ciclo quando faltarem 3h: sai o lembrete de 3h.
3. Rode 20 min depois: sai o segundo aviso, com o texto "Ainda não recebemos".
4. Rode quando faltarem 2h30:
   - o status vira `nao_confirmou` e depois `cancelado` (`status_thread_id = 'no_response_release'`);
   - o evento some do Google;
   - o paciente recebe "liberamos o horário";
   - a clínica recebe o e-mail "Vaga liberada por falta de confirmação";
   - com a lista de espera (EDI-142) ligada, o próximo da fila recebe a oferta no mesmo ciclo.
5. Com a ação **Só avisar a clínica**, o status fica `nao_confirmou` e o evento continua na agenda.
6. Clique em **Cancelar** antes do prazo e não responda ao "Sim/Não": no prazo, o agendamento também vira `nao_confirmou`. Se o clique for depois do prazo, o agendamento não expira.

## 7. Eventos do Google Calendar

1. No Google Agenda do tenant, crie um evento para daqui a 4h10 com o título `Maria Teste - (11) 98888-7777`.
2. Rode o ciclo e confira:

   ```sql
   SELECT id, source, channel, cliente_nome, cliente_telefone, start_at, status
   FROM booking_records WHERE source = 'google_calendar' ORDER BY id DESC;
   ```

3. Mude o horário no Google e rode o ciclo: `start_at` muda e `reminders_sent` volta a 0.
4. Mova o evento para daqui a 5 dias e rode o ciclo: o agendamento continua ativo, com o horário novo.
5. Apague o evento no Google e rode o ciclo: o status vira `cancelado`. O robô confere no Google antes de cancelar; se o Google der erro, nada muda.
6. Na aba Agenda, a lista mostra a origem **Google Agenda**.

## 8. Desligado

Desligue a chave na aba Agenda, agende e rode o ciclo: nenhum lembrete sai.

## 9. Aviso de vaga liberada

1. Portal → **Agenda**: marque **Liberar a vaga** e escolha o template em **Template do aviso de cancelamento** ({{1}} = Primeiro nome, {{2}} = Data e hora). Salve e recarregue: o template continua escolhido.
2. Use um telefone que não escreveu para a empresa nas últimas 24h e deixe o lembrete sem resposta até o prazo.
3. O evento some do Google e o telefone recebe o template de cancelamento.
4. Toque em **Confirmar** no lembrete antigo: a resposta diz que o horário foi cancelado e oferece outro.
5. Escreva "Eu tinha este horário, posso ir?": a IA diz que foi cancelado, não pede nome nem e-mail de novo, não cita agendamento mais antigo e oferece o mesmo horário, se ainda estiver livre, ou outro.
6. Repita sem template e sem e-mail do cliente: o e-mail à empresa traz "não conseguimos avisar o cliente".
