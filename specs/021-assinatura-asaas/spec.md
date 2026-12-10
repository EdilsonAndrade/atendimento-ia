# EDI-139 — Assinatura e cobrança dos planos do InterasisAI Connect (Asaas)

## Contexto

Campanha de teste grátis para as primeiras 5–10 empresas. O lead chama o WhatsApp da InterasisAI,
a IA agenda a ativação, o admin cria o tenant, o login do portal e o teste grátis. No fim do teste
o cliente assina pelo portal (aba **Assinatura**); sem assinatura, a IA para de responder. A
assinatura não aparece no site (a página pública é o EDI-144).

Gateway: **Asaas** (API v3). Sem plano pré-cadastrado no Asaas: o valor vai em cada checkout /
assinatura, então os planos e preços vivem só no nosso banco e mudam pelo admin. O cartão nunca
passa pelo nosso servidor (checkout hospedado do Asaas).

## Decisões

| Tema | Decisão |
|---|---|
| Planos | Tabela `plans`, CRUD no admin (sem delete: `active=false`). Valores em centavos. |
| Sob medida | Preço mensal e implantação por tenant (`custom_*_cents`) sobrescrevem o plano. |
| Teste grátis | Por tenant, no admin: `trial_ends_at` **e** `trial_conversation_limit` (opcional) — o que acabar primeiro. |
| Conversa | Uma sessão de atendimento (`conversation_messages.active_thread_id` distinto) com ao menos uma mensagem do cliente no período. Vale para WhatsApp e widget. |
| Quem é bloqueado | **Só tenants com registro em `tenant_subscriptions`.** Tenants antigos e de demonstração seguem sem bloqueio. |
| O que é bloqueado | Só a resposta da IA (mesmo ponto do limite mensal, antes do LLM). Portal e admin seguem acessíveis. Fail-open em erro de infraestrutura, como o EDI-63. |
| Fim do teste sem assinatura | Bloqueia; assinar reativa na hora (webhook). |
| Pagamento atrasado | `PAYMENT_OVERDUE` → `past_due` com 3 dias de tolerância (`grace_until`) e aviso por e-mail; depois bloqueia. Pagamento confirmado reativa. |
| Limite de conversas do plano ativo | Não bloqueia cliente pagante: aparece no portal/admin como uso do mês. Aviso/upsell fica para depois. |
| Forma de pagamento | Só cartão (checkout `RECURRENT`, ciclo mensal). |
| Implantação | Cobrada em checkout separado de pagamento único (`DETACHED`), só se não dispensada (`setup_fee_waived`) e ainda não paga. |
| Cancelamento | Cliente cancela no portal → `cancel_at_period_end`; a assinatura no Asaas é inativada (sem novas cobranças) e a IA segue até `current_period_end`. |
| Dados de cobrança | Razão social, CPF/CNPJ e e-mail informados pelo cliente na aba Assinatura (o Asaas exige `name` + `cpfCnpj` no cliente). |
| Idempotência | Tabela `billing_events` com o `id` (`evt_...`) de cada webhook; evento repetido é ignorado. |

## Estados da assinatura

`trialing` → (checkout) `pending_payment` → (pago) `active` → (atraso) `past_due` → (pago) `active`
Admin: `suspended` / `active`. Cancelamento: `canceled`.

A IA responde quando:
- `trialing` / `pending_payment`: dentro do prazo do teste e abaixo do limite de conversas do teste;
- `active`: sempre (se `cancel_at_period_end`, até `current_period_end`);
- `past_due`: até `grace_until`;
- `suspended` / `canceled`: nunca.

## Endpoints

### Admin (header `X-Admin-Key`)

- `GET /api/v1/plans` → `[Plan]`
- `POST /api/v1/plans` → `201 Plan` — body `{ name, description, monthly_price_cents, setup_fee_cents, monthly_conversation_limit, features, active, sort_order }`
- `PATCH /api/v1/plans/{plan_id}` → `Plan` (`404` se não existe)
- `GET /api/v1/tenants/{tenant_id}/subscription` → `AdminSubscription` (`404` se o tenant não tem assinatura)
- `PUT /api/v1/tenants/{tenant_id}/subscription` → `AdminSubscription` — body `{ plan_id, trial_days, trial_conversation_limit, custom_monthly_price_cents, custom_setup_fee_cents, setup_fee_waived }`; cria ou atualiza; `404` tenant/plano inexistente, `422` valores inválidos
- `POST /api/v1/tenants/{tenant_id}/subscription/suspend` e `/reactivate` → `AdminSubscription`

`Plan = { id, name, description, monthly_price_cents, setup_fee_cents, monthly_conversation_limit | null, features: string[], active, sort_order }`

`AdminSubscription = { tenant_id, plan, status, trial_ends_at, trial_conversation_limit, trial_conversations_used, conversations_this_month, monthly_price_cents, setup_fee_cents, setup_fee_waived, setup_fee_paid, current_period_end, grace_until, cancel_at_period_end, ai_enabled, asaas_subscription_id }`

### Portal do cliente (Bearer do portal; `tenant_id` do token)

- `GET /api/v1/client/subscription` → `ClientSubscription` (`404` se não há assinatura configurada)
- `GET /api/v1/client/plans` → planos ativos
- `POST /api/v1/client/subscription/checkout` — body `{ plan_id, billing_name, billing_cpf_cnpj, billing_email }` → `{ checkout_url }`; `409` se já ativa; `422` dados inválidos; `503` Asaas indisponível
- `POST /api/v1/client/subscription/setup-fee/checkout` → `{ checkout_url }`; `409` se dispensada ou já paga
- `POST /api/v1/client/subscription/cancel` → `204`; `409` se não ativa

`ClientSubscription = { plan: { id, name, monthly_price_cents, setup_fee_cents, monthly_conversation_limit }, status, ai_enabled, trial_days_left, trial_conversations_left, conversations_this_month, current_period_end, grace_until, cancel_at_period_end, setup_fee_due, billing: { name, cpf_cnpj, email } | null }`

### Webhook

- `POST /api/v1/webhook/asaas` — valida `asaas-access-token` contra `ASAAS_WEBHOOK_TOKEN` (`401` se diferente). Eventos tratados: `CHECKOUT_PAID`, `SUBSCRIPTION_CREATED`, `SUBSCRIPTION_INACTIVATED`, `SUBSCRIPTION_DELETED`, `PAYMENT_CONFIRMED`, `PAYMENT_RECEIVED`, `PAYMENT_OVERDUE`. Demais eventos: `200` sem efeito.

Variáveis: `ASAAS_API_KEY`, `ASAAS_BASE_URL` (`https://api-sandbox.asaas.com/v3` ou `https://api.asaas.com/v3`), `ASAAS_WEBHOOK_TOKEN`, `CLIENT_PORTAL_URL` (já existe; base das URLs de retorno do checkout).

## Critérios de aceite

1. Admin cadastra/edita planos e configura teste por tenant (dias, conversas, preço sob medida, dispensa de implantação).
2. Tenant em teste: IA responde até acabar o prazo ou o limite de conversas; depois para.
3. Cliente assina pelo portal → checkout do Asaas → webhook marca `active` e a IA volta na hora.
4. Pagamento atrasado → `past_due`, e-mail de aviso, IA para após 3 dias; pagamento confirmado reativa.
5. Cancelamento mantém a IA até o fim do período pago.
6. Webhook repetido não duplica efeito; token inválido → `401`.
7. Tenants sem assinatura configurada não são afetados.

## Fora do escopo

Página pública e cadastro sem login (EDI-144), Pix/boleto, plano anual, cobrança de excedente.
