# Implementation Plan: Cartão da Meta no WhatsApp Oficial (EDI-161)

**Branch**: `feat/EDI-161-cartao-meta-whatsapp` (backend e web) | **Date**: 2026-12-31 | **Spec**: [spec.md](spec.md)

## Summary

1. Mostrar no portal e no admin a situação do cartão, com os sinais confiáveis que a Meta nos dá e as mensagens cobradas entregues.
2. Levar o cliente à tela da conta dele, com passo a passo ilustrado em 3 idiomas.
3. Guardar o id de cada mensagem enviada para reconhecer a recusa por pagamento, tirar a mensagem de "enviada", avisar e mandar o lembrete por e-mail.

Detalhes: [research.md](research.md) · [data-model.md](data-model.md) · [contracts/api.md](contracts/api.md) · [quickstart.md](quickstart.md)

## Technical Context

**Language/Version**: Python 3.13; TypeScript / Next.js 16 (interasisai-web)
**Primary Dependencies**: FastAPI, psycopg 3, httpx, Alembic; React, next-intl. Nenhuma nova.
**Storage**: PostgreSQL (migration `0025_wa_payment_status`)
**Testing**: pytest (`tests/unit`, `tests/integration`); Jest, ESLint, tsc
**Project Type**: API + web em repositórios separados
**Performance Goals**: consulta à Meta com limite de 5 s, sem travar o resto da tela
**Constraints**: falha ao registrar um envio nunca derruba o envio; nenhum dado de cartão, telefone ou texto nas tabelas novas
**Scale/Scope**: 2 rotas novas, 1 módulo novo, 2 tabelas, 1 card no portal e 1 no admin

## Constitution Check

| Princípio | Resultado |
|---|---|
| I. Isolamento por tenant | PASS: tudo tem `tenant_id`; no portal ele vem do token; o webhook o descobre pelo número conectado; toda atualização filtra por tenant |
| II. API-first | PASS: duas rotas versionadas com schema; telas só no interasisai-web |
| III. Clean Architecture | PASS: módulo novo `whatsapp_billing` com Domain/Application/Infrastructure e ports; os outros módulos entram por ports montados na composição |
| IV. Segurança | PASS: login do portal, `X-Admin-Key`, assinatura do webhook mantida; token da Meta não sai do backend nem vai para log |
| V. Assíncrono | PASS: o webhook só grava; o e-mail sai no ciclo do robô |
| VI. Testes | PASS: toda tarefa traz os testes; unitários com dublês e integração HTTP (sucesso, isolamento entre 2 tenants, 401/404) |

**Depois do desenho**: PASS, sem violações a justificar. Nenhum prompt novo; os e-mails reaproveitam os textos já editáveis no admin.

## Project Structure

```text
modules/whatsapp_billing/                      # novo
├── domain/payment.py                          # situação, código 131042, URL, fim do aviso
├── application/ports.py
├── application/get_billing_status.py
├── application/record_sent_message.py         # grava envio + aplica recusa que chegou antes
├── application/handle_delivery_status.py      # entrega, cobrança e recusa
├── infrastructure/meta_billing_gateway.py
├── infrastructure/postgres_billing_repository.py
└── composition.py
app/schemas/whatsapp_billing.py                # novo
app/api/v1/endpoints/whatsapp_billing.py       # novo: rotas do portal e do admin
migrations/versions/0025_wa_payment_status.py  # novo

# Alterados
app/main.py · app/api/v1/webhooks/whatsapp_meta.py
modules/whatsapp_official/{application/ports,application/official_connection,domain/webhook}.py
modules/whatsapp_official/infrastructure/{meta_graph_gateway,meta_reply_channel}.py
modules/whatsapp_templates/application/send_template.py
modules/webhook/whatsapp.py                    # liga a resposta da IA ao id da Meta
modules/presence_confirmation/{domain/booking,domain/schedule,application/ports,application/run_presence_cycle}.py
modules/presence_confirmation/infrastructure/{whatsapp_presence_sender,postgres_booking_repository}.py
modules/results_panel/infrastructure/postgres_results_repository.py
modules/conversation_history/                  # delivery_status e expurgo

tests/unit/test_whatsapp_billing.py · tests/integration/test_whatsapp_billing_api.py   # novos

# interasisai-web
src/services/whatsappBilling.ts
src/components/whatsapp-billing/{WhatsAppBillingCard,BillingGuide,BillingGuideIllustrations}.tsx
src/components/portal/PortalOfficialWhatsAppPanel.tsx   # troca o aviso fixo
src/components/admin/tenants/{TenantWhatsAppBillingCard,TenantDetails}.tsx
src/app/api/admin/tenants/[tenantId]/whatsapp-official/billing/route.ts
src/lib/clientPortalSession.ts · src/i18n/locales/{pt-BR,en,es}/portal.json
```

## Decisões

- **Caminhos de envio cobertos**: lembretes (D1), lista de espera (D2), recuperação (D3), retorno (D4), modelos, respostas da IA e envio de teste. Todos registram o id.
- **Recusa na hora do envio**: não é mais tratada como falha passageira, para não repetir a cada ciclo. O lembrete cai no e-mail, que já existe; sem e-mail, fica como não enviado.
- **D2, D3 e D4**: a mensagem é marcada como recusada no histórico e o aviso aparece, mas o estado próprio (oferta, tentativa, retorno) e o envio por e-mail **não** mudam nesta entrega. Confirmado com o usuário em 2027-01-01: e-mail só para lembretes de agendamento.
- **Ilustrações**: desenhos em SVG com os textos vindos das traduções: um desenho serve aos 3 idiomas. Cartão "•••• 0000", empresa e identificação fictícios.
- **Voltar da Meta**: a situação é consultada de novo quando a janela do portal ganha foco e pelo botão "Verificar de novo".

## Riscos

| Risco | Saída |
|---|---|
| A Meta não devolve o cartão com o nosso acesso | Confirmado no T001. Usamos outros sinais (R1); sem sinal, `unknown` |
| A Meta retira os campos de marketing | cada campo é consultado à parte; a entrega cobrada continua valendo |
| O endereço direto muda ou não abre | passo a passo pela lista de contas + nome e identificação |
| Publicação fora de ordem | backend e migration primeiro; o web trata erro como "não foi possível verificar" |
