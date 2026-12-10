# D2 — Fila de espera e encaixe automático: guia de teste

Spec e critérios de aceite: doc "Specs de agenda e follow-up – Connect", seção D2.
Depende da D1 (tabela `booking_records`): a branch sai de `feat/d1-confirmacao-presenca`.

```bash
API=https://api.interasisai.com.br      # ou http://localhost:8000
KEY=<ADMIN_API_KEY>
TENANT=1234
```

## 0. Antes de testar

- A migration `0019_waitlist` roda sozinha na subida.
- Mesmo `.env` da D1 (`PRESENCE_LINK_SECRET`, SMTP). O ciclo da fila roda no mesmo loop do robô da D1 (a cada 10 min).
- Entre 21h e 8h nenhuma oferta sai (mesmo silêncio da D1). Vaga a menos de 2 h do horário não é ofertada.
- Tenha 3 números de WhatsApp de teste (A = quem cancela, B e C = fila).

## 1. Ligar a fila no tenant

```bash
curl -s -X PUT "$API/api/v1/tenants/$TENANT/waitlist-settings" \
  -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"enabled": true, "round_size": 3, "offer_minutes": 60, "waitlist_days": 14, "release_no_shows": false}'
```

Para testar a 2ª rodada sem esperar 1 h use `"offer_minutes": 5`. Desligar: `{"enabled": false}`.
Esperado: `round_size` fora de 1–10 devolve 422; tenant inexistente devolve 404.

## 2. Entrar na fila (agente)

1. Do WhatsApp **B**, peça um horário num dia sem vaga. O agente oferece a fila; aceite
   ("pode me colocar na fila para sexta à tarde").
2. Repita com **C**.

```sql
SELECT id, cliente_nome, cliente_telefone, servico, window_start, window_end, period, status, expires_at
FROM waitlist_entries WHERE tenant_id = '1234' ORDER BY id DESC;
```

Esperado: duas linhas `ativo`, `expires_at` = hoje + 14 dias. "Me tira da fila" pelo WhatsApp → `saiu`.

## 3. Abrir a vaga e ver a oferta

1. Do WhatsApp **A**, agende um horário no dia/período da fila e depois peça para cancelar.
2. Force um ciclo:

```bash
curl -s -X POST "$API/api/v1/waitlist/run-cycle" -H "X-Admin-Key: $KEY"
```

Esperado: `{"offers_opened": 1, "offers_sent": 2, ...}`; B e C recebem
"Abriu uma vaga para Corte ... Responda SIM nos próximos 60 minutos" (sem o nome de A).

```sql
SELECT id, source_booking_id, slot_start, servico, status, round, round_started_at FROM slot_offers ORDER BY id DESC LIMIT 5;
SELECT id, offer_id, kind, cliente_nome, round, channel, status FROM slot_offer_candidates ORDER BY id DESC LIMIT 10;
```

Rodar o ciclo de novo antes de `offer_minutes` não reenvia nada.

## 4. Primeiro "sim" leva

1. Responda **SIM** do WhatsApp **C**. O agente confirma a vaga (tool `aceitar_vaga`).
2. Responda **SIM** do WhatsApp **B** logo depois.

Esperado:
- C: evento novo no Google ("Corte - <nome de C>") + convite .ics se tiver e-mail; `slot_offers.status = preenchida`.
- B: recebe "a vaga ... já foi preenchida" e o agente diz com gentileza que a vaga foi preenchida.
- A recepção recebe "Encaixe feito: ..." por e-mail; `waitlist_entries` de C = `encaixado`.
- Nunca dois eventos no mesmo horário.

## 5. Adiantar um horário já marcado

1. Do WhatsApp **B**, agende algo para daqui a 3+ dias. O agente pergunta se quer ser avisado se abrir antes; diga sim.
   `SELECT id, wants_earlier FROM booking_records WHERE cliente_telefone LIKE '%<B>' ORDER BY id DESC LIMIT 1;` → `true`.
2. Abra uma vaga antes (passo 3) e responda **SIM** em B.

Esperado: evento novo no horário vago com a duração do agendamento de B; o antigo é apagado
no Google, fica `remarcado` e vira oferta no próximo ciclo (`slot_offers` nova para ele).
Agendamento de B mais longo que a vaga: B não recebe a oferta.

## 6. Oferta por e-mail (site)

1. No chat do site, entre na fila só com e-mail.
2. Abra a vaga e rode o ciclo: chega um e-mail com o link `.../api/v1/vaga/<token>`.
3. Abrir o link mostra a vaga e o botão **Quero esta vaga** (nada muda só por abrir).
4. Clique: "Vaga confirmada". Abrir de novo: "Você já confirmou esta vaga".

## 7. Sem candidatos / Google ocupado / menos de 2 h

- Cancele um horário que ninguém da fila aceita → ciclo encerra a oferta e a recepção recebe "Vaga não preenchida".
- Ocupe o horário no Google antes do ciclo → oferta encerrada, ninguém recebe.

## 8. Liberar quem não confirmou (opcional, D1 + D2)

1. `PUT .../waitlist-settings` com `{"release_no_shows": true}`.
2. Deixe um agendamento chegar a `nao_confirmou` (guia da D1) com o pedido entregue por WhatsApp/e-mail.
3. Rode o ciclo: o evento é apagado, o cliente recebe "Como não recebemos a confirmação, liberamos o seu
   horário ... é só responder esta mensagem", e a vaga entra na fila (passo 3).
   Quem ficou `nao_confirmou` sem pedido entregue (`last_request_channel = 'none'`) não é liberado.

## 9. Testes automáticos

```bash
pytest tests/unit -q
pytest tests/unit/test_waitlist.py -q
```

## Limitações conhecidas

- Meta oficial fora da janela de 24 h: a oferta precisa de template aprovado; sem template, cai no e-mail (se houver).
- No site o aceite é só pelo link do e-mail (o telefone digitado no site não é verificado).
