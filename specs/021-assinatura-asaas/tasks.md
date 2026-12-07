# Tarefas — EDI-139

## Backend

- [x] T01 Migration `0018_billing` (plans + 3 planos iniciais, tenant_subscriptions, billing_events)
- [x] T02 Domain: `Plan`, `Subscription`, `ai_allowed`, preço efetivo
- [x] T03 Application: ports, planos, assinaturas (admin + cliente), checagem de acesso, webhook
- [x] T04 Infrastructure: repositórios Postgres, contador de conversas, `AsaasGateway`, aviso por e-mail
- [x] T05 Schemas + routers (admin, cliente, webhook) registrados no `main.py`
- [x] T06 Bloqueio da IA no WhatsApp e no widget
- [x] T07 Testes unitários (domínio, casos de uso, webhook com idempotência)

## Front

- [ ] T08 Admin: página Planos + proxies
- [ ] T09 Admin: card Assinatura no tenant + proxies
- [ ] T10 Portal: aba Assinatura + allowlist do proxy do portal
- [ ] T11 i18n (pt-BR/en/es) e testes dos componentes

## Validação

- [ ] T12 Sandbox Asaas: checkout recorrente, implantação, webhooks reais (guia de teste)
