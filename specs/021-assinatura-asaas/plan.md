# Plano — EDI-139 Assinatura (Asaas)

## Backend (agendamento-ia)

Módulo novo `modules/billing/` no mesmo padrão dos outros (domain / application / infrastructure).

- **domain**
  - `plan.py`: `Plan` + validação (preços ≥ 0, limite ≥ 1 ou `None`, nome obrigatório).
  - `subscription.py`: `Subscription`, status, preço efetivo (sob medida sobrescreve o plano) e
    `ai_allowed(now, trial_conversations_used)` — regra única de bloqueio.
- **application**
  - `ports.py`: repositórios, `BillingGateway` (Asaas), `ConversationCounter`, `BillingEventStore`, `BillingNotifier`.
  - `plans.py`: CRUD de planos (admin).
  - `subscriptions.py`: configuração pelo admin (teste, preço, suspender/reativar) e fluxo do cliente
    (ver, checkout, implantação, cancelar).
  - `check_subscription_access.py`: `execute(tenant_id) -> bool` bloqueado; sem assinatura → livre;
    fail-open em erro.
  - `asaas_webhook.py`: aplica os eventos com idempotência.
- **infrastructure**: Postgres (planos, assinaturas, eventos, contador de conversas em
  `conversation_messages`), `AsaasGateway` (httpx: clientes, checkouts, inativar assinatura) e aviso
  por e-mail (`SmtpEmailSender` + destinatários do tenant e globais).
- **migration** `0018_billing`: `plans` (com os 3 planos iniciais), `tenant_subscriptions`, `billing_events`.
- **interface**: `app/schemas/billing.py`; routers admin (`plans`, `tenants/{id}/subscription`),
  cliente (`client/subscription`, `client/plans`) e webhook (`webhook/asaas`).
- **bloqueio**: `CheckSubscriptionAccessUseCase` logo após o limite mensal em
  `modules/webhook/whatsapp.py` e `app/api/v1/endpoints/chat.py`.

### Asaas

- Cliente: `POST /customers` (`name`, `cpfCnpj`, `email`, `externalReference=tenant_id`); reaproveita o `cus_...` salvo.
- Assinatura: `POST /checkouts` com `billingTypes=["CREDIT_CARD"]`, `chargeTypes=["RECURRENT"]`,
  `subscription={cycle: MONTHLY, nextDueDate: hoje}`, `items=[{name, quantity: 1, value}]`,
  `callback={successUrl, cancelUrl}` (portal), `externalReference=tenant_id`, `customer`.
- Implantação: `POST /checkouts` com `chargeTypes=["DETACHED"]`.
- Vínculo dos eventos: checkout salvo (`asaas_checkout_id` / `asaas_setup_checkout_id`);
  `SUBSCRIPTION_CREATED` traz `checkoutSession` → salva `asaas_subscription_id`; pagamentos trazem `subscription`.
- Cancelar: `PUT /subscriptions/{id}` com `status=INACTIVE`.
- **Validar no sandbox**: campos obrigatórios do checkout (`imageBase64` nos itens) e o payload real
  do `CHECKOUT_PAID`/`SUBSCRIPTION_CREATED`. O parser ignora campos desconhecidos.

## Front (interasisai-web)

- Admin: página **Planos** (lista + formulário) e card **Assinatura** no detalhe do tenant.
- Portal: aba **Assinatura** (status, teste restante, uso do mês, formulário de dados de cobrança →
  checkout, implantação, cancelar). Proxies server-side como os existentes.
