# D5 — Painel de resultados: guia de teste

Spec e critérios de aceite: doc "Specs de agenda e follow-up – Connect", seção D5.
Depende da D1 a D4 (a branch sai de `feat/d4-lembrete-retorno`). A tela fica no front
`interasisai-web` (PR próprio, menu **Resultados** do portal).

```bash
API=https://api.interasisai.com.br      # ou http://localhost:8000
KEY=<ADMIN_API_KEY>
TENANT=1234
```

## 0. Antes de testar

- A migration `0022_results_panel` roda sozinha na subida. Ela só cria `tenant_results_settings`
  (ticket médio). Os números saem das tabelas da D1 a D4.
- Período em dias locais do tenant (`tenant_presence_settings.timezone`, padrão `America/Sao_Paulo`),
  `start` e `end` inclusivos. Sem nenhum dos dois, vale o mês atual até hoje. No máximo 366 dias.
- Os dados só existem a partir do deploy da D1. O campo `dados_desde` traz o primeiro registro do tenant.
- Valor em R$ (`horarios_recuperados.valor`) só aparece com ticket médio cadastrado. Sem ele, vem `null`.
- "Horários recuperados" = preenchimentos (fila + adiantar) + leads que agendaram + retornos que agendaram.
- Agendamento conta para a recuperação de leads e para o retorno quando nasce em até 30 dias do envio.

## 1. Endpoints

### Portal do cliente (token do portal, o tenant vem do token)

| Método | Rota | Corpo / query | Resposta |
|---|---|---|---|
| GET | `/api/v1/client/results` | `?start=AAAA-MM-DD&end=AAAA-MM-DD` (opcionais) | `ResultsResponse` (abaixo) |
| GET | `/api/v1/client/results/settings` | — | `{"average_ticket": "150.00" \| null}` |
| PATCH | `/api/v1/client/results/settings` | `{"average_ticket": 150}` (`null` ou `0` apaga) | igual ao GET |

O navegador chama pelo proxy do front: `/api/portal/client/results` e `/api/portal/client/results/settings`.
Erros: 401 sem sessão, 403 com senha temporária, 422 com período inválido (fim antes do início,
mais de 366 dias) ou ticket negativo/não numérico/maior que 999.999,99.

### Admin (`X-Admin-Key`)

| Método | Rota | Corpo / query |
|---|---|---|
| GET | `/api/v1/tenants/{tenant_id}/results` | `?start=&end=` |
| GET | `/api/v1/tenants/{tenant_id}/results-settings` | — |
| PUT | `/api/v1/tenants/{tenant_id}/results-settings` | `{"average_ticket": 150}` |

Tenant inexistente → 404.

### `ResultsResponse`

```json
{
  "periodo": {"start": "2026-11-01", "end": "2026-11-16", "timezone": "America/Sao_Paulo"},
  "dados_desde": "2026-11-17",
  "ticket_medio": null,
  "confirmacao": {"pedidos_enviados": 3, "confirmados": 1, "cancelados_antecipado": 1, "nao_confirmou": 1},
  "fila_espera": {"vagas_abertas": 2, "preenchidas_fila": 1, "preenchidas_adiantar": 0},
  "recuperacao_leads": {"leads_contatados": 3, "responderam": 1, "agendaram": 1},
  "retorno": {"lembretes_enviados": 1, "agendaram": 1},
  "horarios_recuperados": {"total": 3, "preenchimentos": 1, "recuperacao_leads": 1, "retorno": 1, "valor": null},
  "semanal": [{"semana_inicio": "2026-10-26", "recuperados": 0, "confirmados": 0}, "..."]
}
```

`semanal`: uma linha por semana (segunda-feira) que toca o período, com recuperados e confirmados.

## 2. Testar pelo admin

```bash
curl -s "$API/api/v1/tenants/$TENANT/results" -H "X-Admin-Key: $KEY"
curl -s "$API/api/v1/tenants/$TENANT/results?start=2026-11-01&end=2026-11-30" -H "X-Admin-Key: $KEY"
curl -s -X PUT "$API/api/v1/tenants/$TENANT/results-settings" -H "X-Admin-Key: $KEY" \
  -H "Content-Type: application/json" -d '{"average_ticket": 150}'
curl -s "$API/api/v1/tenants/$TENANT/results" -H "X-Admin-Key: $KEY"   # agora com "valor" = total × 150
curl -s -X PUT "$API/api/v1/tenants/$TENANT/results-settings" -H "X-Admin-Key: $KEY" \
  -H "Content-Type: application/json" -d '{"average_ticket": null}'      # volta a não mostrar R$
```

## 3. Conferir cada número com SQL

Troque `:t`, `:ini` e `:fim`. `:ini` é o primeiro dia às 00h e `:fim` é o dia **seguinte** ao último,
às 00h, no fuso do tenant (ex.: novembro: `'2026-11-01 00:00-03'` e `'2026-11-17 00:00-03'`).

```sql
-- confirmacao.pedidos_enviados
SELECT count(*) FROM booking_records WHERE tenant_id = :t AND confirmation_requests_sent > 0
  AND last_request_at >= :ini AND last_request_at < :fim;
-- confirmacao.confirmados
SELECT count(*) FROM booking_records WHERE tenant_id = :t AND confirmation_requests_sent > 0
  AND status = 'confirmado' AND status_changed_at >= :ini AND status_changed_at < :fim;
-- confirmacao.cancelados_antecipado
SELECT count(*) FROM booking_records WHERE tenant_id = :t AND confirmation_requests_sent > 0
  AND status = 'cancelado' AND status_changed_at < start_at
  AND status_changed_at >= :ini AND status_changed_at < :fim;
-- confirmacao.nao_confirmou
SELECT count(*) FROM booking_records WHERE tenant_id = :t AND status = 'nao_confirmou'
  AND status_changed_at >= :ini AND status_changed_at < :fim;

-- fila_espera.vagas_abertas
SELECT count(*) FROM slot_offers WHERE tenant_id = :t AND created_at >= :ini AND created_at < :fim;
-- fila_espera.preenchidas_fila / preenchidas_adiantar
SELECT c.kind, count(*) FROM slot_offers o JOIN slot_offer_candidates c ON c.id = o.filled_by_candidate_id
WHERE o.tenant_id = :t AND o.status = 'preenchida' AND o.updated_at >= :ini AND o.updated_at < :fim
GROUP BY c.kind;

-- recuperacao_leads.leads_contatados (só envios do robô: attempts > 0)
SELECT count(*) FROM follow_up_queue WHERE tenant_id = :t AND attempts > 0
  AND last_attempt_at >= :ini AND last_attempt_at < :fim;
-- recuperacao_leads.responderam
SELECT count(*) FROM follow_up_queue WHERE tenant_id = :t AND attempts > 0
  AND closed_reason IN ('cliente respondeu', 'cliente agendou')
  AND last_attempt_at >= :ini AND last_attempt_at < :fim;
-- recuperacao_leads.agendaram
SELECT count(*) FROM follow_up_queue q WHERE q.tenant_id = :t AND q.attempts > 0
  AND q.last_attempt_at >= :ini AND q.last_attempt_at < :fim
  AND (q.closed_reason = 'cliente agendou' OR EXISTS (
        SELECT 1 FROM booking_records b WHERE b.tenant_id = q.tenant_id AND b.base_thread_id = q.base_thread_id
          AND b.status <> 'cancelado' AND b.created_at > q.last_attempt_at
          AND b.created_at <= q.last_attempt_at + interval '30 days'));

-- retorno.lembretes_enviados
SELECT count(*) FROM return_reminders WHERE tenant_id = :t AND status = 'enviado'
  AND updated_at >= :ini AND updated_at < :fim;
-- retorno.agendaram (mesmo cliente: últimos 8 dígitos do telefone ou e-mail)
SELECT count(*) FROM return_reminders r JOIN booking_records b0 ON b0.id = r.booking_id
WHERE r.tenant_id = :t AND r.status = 'enviado' AND r.updated_at >= :ini AND r.updated_at < :fim
  AND EXISTS (SELECT 1 FROM booking_records b
      WHERE b.tenant_id = r.tenant_id AND b.id <> b0.id AND b.status <> 'cancelado'
        AND b.created_at > r.updated_at AND b.created_at <= r.updated_at + interval '30 days'
        AND ((b0.cliente_telefone IS NOT NULL
              AND length(regexp_replace(b0.cliente_telefone, '\D', '', 'g')) >= 8
              AND right(regexp_replace(coalesce(b.cliente_telefone, ''), '\D', '', 'g'), 8)
                = right(regexp_replace(b0.cliente_telefone, '\D', '', 'g'), 8))
             OR (b0.cliente_email IS NOT NULL AND lower(b.cliente_email) = lower(b0.cliente_email))));

-- horarios_recuperados.total = preenchidas_fila + preenchidas_adiantar + recuperacao_leads.agendaram + retorno.agendaram
-- horarios_recuperados.valor = total × ticket médio
SELECT average_ticket FROM tenant_results_settings WHERE tenant_id = :t;
```

Todas as consultas filtram `tenant_id`; o endpoint do portal usa o tenant do token, nunca um parâmetro.

## 4. Testar pelo portal

1. Entre no portal do cliente (`/portal`) com um usuário do tenant.
2. Clique em **Resultados**. Confira os cards contra o SQL da seção 3 (período padrão: mês atual).
3. Troque o período e veja os números e o gráfico semanal mudarem.
4. Cadastre o ticket médio (ex.: 150) e salve: aparece "Valor estimado recuperado". Apague e o R$ some.
5. Entre com um usuário de outro tenant: os números são só dele.

## 5. Testes automáticos

```bash
PYTHONPATH=. python -m pytest tests/unit -q
PYTHONPATH=. python -m pytest tests/unit/test_results_panel.py -q
```
