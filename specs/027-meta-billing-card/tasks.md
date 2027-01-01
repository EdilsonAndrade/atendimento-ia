# Tasks: Cartão da Meta no WhatsApp Oficial (EDI-161)

**Input**: `specs/027-meta-billing-card/` (spec, plan, research, data-model, contracts, quickstart)

`[P]` = pode andar em paralelo. `WEB:` = repositório `C:\projects\interasisai-web`. **(BID)** = sai se o T002 mostrar que o endereço abre só com `asset_id`.
Em cada tarefa, os testes são escritos antes do código. Os comandos de teste são passados ao usuário, conforme o CLAUDE.md.

## Phase 1: Validação na Meta e preparação

- [ ] T001 Usuário roda a consulta do `specs/027-meta-billing-card/quickstart.md` na conta com cartão. **Trava a US1**: sem `primary_funding_id` presente, parar e decidir de novo. *Teste: a própria consulta.*
- [ ] T002 Usuário abre os dois endereços curtos do `specs/027-meta-billing-card/quickstart.md`; registrar o resultado em `specs/027-meta-billing-card/research.md` (R2). *Teste: o próprio acesso.*
- [ ] T003 WEB: criar a branch `feat/EDI-161-cartao-meta-whatsapp` a partir da `main` atualizada em `C:\projects\interasisai-web`. *Sem teste: preparação.*

## Phase 2: Base (bloqueia as histórias)

- [ ] T004 Criar `migrations/versions/0025_wa_payment_status.py` (upgrade e downgrade) com as 2 tabelas e as colunas do `data-model.md`. *Testes: `tests/unit/test_alembic_revisions.py` (cadeia única); novo caso: id com até 32 caracteres.*
- [ ] T005 [P] Criar `modules/whatsapp_billing/domain/payment.py`: situações, código 131042, montagem do endereço, regra de cobrança e de fim do aviso. *Testes em `tests/unit/test_whatsapp_billing.py`: 131042 é pagamento e 131031/131049 não; endereço direto e lista; `billable` verdadeiro/falso/ausente e `pricing.type`; só entrega cobrada posterior resolve.*
- [ ] T006 Criar `modules/whatsapp_billing/application/ports.py` e `modules/whatsapp_billing/infrastructure/postgres_billing_repository.py` (envios, recusas, última recusa em aberto, resolver). *Testes em `tests/integration/test_whatsapp_billing_repository.py`: recusa repetida grava uma vez; tenant B não vê a do A; conta antiga não vale para a nova; resolver só fecha anteriores.*

## Phase 3: US1 - Ver se falta o cartão (P1) 🎯 MVP

**Objetivo**: situação real no portal e no admin. **Teste independente**: contas com cartão, sem cartão e Meta fora do ar.

- [ ] T007 [P] [US1] Criar `modules/whatsapp_billing/infrastructure/meta_billing_gateway.py` (limite de 5 s). *Testes em `tests/unit/test_whatsapp_billing.py` com HTTP falso: campo presente → `configured`; ausente com `id` certo → `missing`; 4xx, 5xx, tempo esgotado e corpo inesperado → `unknown`; token fora das mensagens de erro.*
- [ ] T008 [US1] Criar `modules/whatsapp_billing/application/get_billing_status.py` e `modules/whatsapp_billing/composition.py`. *Testes em `tests/unit/test_whatsapp_billing.py`: as 3 situações; nome salvo quando a Meta falha; token ilegível → `unknown`; sem conexão → erro de não conectado.*
- [ ] T009 [US1] Criar `app/schemas/whatsapp_billing.py` e `app/api/v1/endpoints/whatsapp_billing.py` (portal e admin) e registrar em `app/main.py`. *Testes em `tests/integration/test_whatsapp_billing_api.py`: 200 com o contrato nos dois; 401 sem login e sem chave; 404 sem conexão e tenant inexistente; Meta fora do ar → 200 `unknown`; o tenant vem do token e B não vê A.*
- [ ] T010 [P] [US1] WEB: criar `src/services/whatsappBilling.ts`, liberar a rota em `src/lib/clientPortalSession.ts` e criar o proxy `src/app/api/admin/tenants/[tenantId]/whatsapp-official/billing/route.ts`. *Testes: `src/lib/clientPortalSession.test.ts` (GET liberado, POST não); `route.test.ts` ao lado do proxy (401 sem sessão, repasse com a chave).*
- [ ] T011 [US1] WEB: criar `src/components/whatsapp-billing/WhatsAppBillingCard.tsx`, trocar o aviso fixo em `src/components/portal/PortalOfficialWhatsAppPanel.tsx` e pôr os textos em `src/i18n/locales/{pt-BR,en,es}/portal.json`. *Testes em `WhatsAppBillingCard.test.tsx` e `PortalOfficialWhatsAppPanel.test.tsx`: as 3 situações; sem aviso amarelo com cartão; erro da API = "não foi possível verificar"; nova consulta ao voltar o foco; 401 encerra a sessão.*
- [ ] T012 [US1] WEB: criar `src/components/admin/tenants/TenantWhatsAppBillingCard.tsx` e incluir em `src/components/admin/tenants/TenantDetails.tsx`. *Testes em `TenantWhatsAppBillingCard.test.tsx`: as 3 situações; 404 não mostra o card; troca de tenant recarrega.*

**Checkpoint**: MVP pronto para publicar.

## Phase 4: US2 - Aviso de recusa por pagamento (P1)

**Objetivo**: recusa tira a mensagem de "enviada", avisa e manda o lembrete por e-mail. **Teste independente**: webhook simulado com 131042.

- [ ] T013 [US2] Devolver o id da Meta nos envios e pôr `code` em `MetaRequestError`: `modules/whatsapp_official/application/ports.py`, `modules/whatsapp_official/infrastructure/meta_graph_gateway.py`, `modules/whatsapp_official/infrastructure/meta_reply_channel.py`. *Testes em `tests/unit/test_whatsapp_official.py`: id em texto, botões e modelo; resposta sem id → `None` sem erro; código 131042 na exceção.*
- [ ] T014 [P] [US2] Ler `error_codes`, `timestamp` e cobrança em `modules/whatsapp_official/domain/webhook.py`. *Testes em `tests/unit/test_whatsapp_official.py`: falha com código, entrega com e sem `pricing`, payload incompleto.*
- [ ] T015 [US2] Criar `modules/whatsapp_billing/application/record_sent_message.py`. *Testes em `tests/unit/test_whatsapp_billing.py`: grava a origem; erro no banco não derruba o envio; recusa que chegou antes é aplicada; recusa na hora grava sem id.*
- [ ] T016 [US2] Criar `modules/whatsapp_billing/application/handle_delivery_status.py`. *Testes em `tests/unit/test_whatsapp_billing.py`: recusa por pagamento; outro motivo ignorado; repetida = uma vez; falha no meio é retomada; mensagem desconhecida só avisa; status atrasado não desfaz; `pricing` no `sent` + entrega depois resolve; entrega gratuita não resolve; número sem conexão ignorado.*
- [ ] T017 [US2] Marcar a recusa no histórico em `modules/conversation_history/` (`delivery_status`, sair do contexto pendente) e ligar a resposta da IA ao envio em `modules/webhook/whatsapp.py`. *Testes em `tests/integration/test_postgres_conversation_message_repository.py` e `tests/unit/test_conversation_control.py`: marca só a linha certa e do tenant certo; a IA não recebe a recusada como contexto; Evolution segue igual.*
- [ ] T018 [US2] Registrar o id nos envios: `modules/presence_confirmation/infrastructure/whatsapp_presence_sender.py`, `modules/whatsapp_templates/application/send_template.py`, `modules/whatsapp_official/application/official_connection.py`; recusa 131042 na hora deixa de ser passageira. *Testes em `tests/unit/test_presence_confirmation.py`, `test_whatsapp_templates.py` e `test_whatsapp_official.py`: origem e número do pedido; D2 a D4 sem origem; 131042 na hora com e-mail → e-mail, sem e-mail → não repete; outro erro continua repetindo.*
- [ ] T019 [US2] Pedidos recusados no agendamento: `modules/presence_confirmation/domain/booking.py`, `modules/presence_confirmation/application/ports.py`, `modules/presence_confirmation/infrastructure/postgres_booking_repository.py` e a contagem em `modules/results_panel/infrastructure/postgres_results_repository.py`. *Testes em `tests/unit/test_presence_confirmation.py`, `tests/unit/test_results_panel.py` e `tests/integration/test_whatsapp_billing_repository.py`: `sent` só com recebidos; marcar duas vezes = uma; horário remarcado ignora recusa antiga; já respondeu = ignora; painel não conta recusados.*
- [ ] T020 [US2] Ação `email_fallback` em `modules/presence_confirmation/domain/schedule.py` e `modules/presence_confirmation/application/run_presence_cycle.py`. *Testes em `tests/unit/test_presence_confirmation.py`: um e-mail só, mesmo com 2 processos; respeita silêncio e prazo; falha do servidor de e-mail tenta de novo; sem e-mail não envia; nada recebido não vira "não confirmou"; um pedido recebido e outro recusado ainda vira; lembrete vencido tem prioridade.*
- [ ] T021 [US2] Ligar tudo em `app/api/v1/webhooks/whatsapp_meta.py` e `modules/whatsapp_billing/composition.py`. *Testes em `tests/integration/test_whatsapp_billing_api.py`: webhook assinado com 131042 → a rota devolve `last_payment_failure_at`; outro tenant segue `null`; assinatura inválida → 401; falha ao gravar sem nada enfileirado → 503; com mensagem enfileirada → 200.*
- [ ] T022 [P] [US2] Apagar envios com mais de 90 dias em `modules/conversation_history/application/purge_expired_messages.py`, por port. *Testes em `tests/unit/test_purge_expired_messages_use_case.py`: chama o port; falha nele não para o expurgo do histórico.*
- [ ] T023 [US2] WEB: aviso com a data em `src/components/whatsapp-billing/WhatsAppBillingCard.tsx` (portal e admin) e textos em `src/i18n/locales/{pt-BR,en,es}/portal.json`. *Testes em `WhatsAppBillingCard.test.tsx`: aparece com data, inclusive com cartão; some com `null`; data no idioma da tela.*

## Phase 5: US3 - Chegar ao lugar certo na Meta (P2)

**Objetivo**: um clique até a conta do WhatsApp. **Teste independente**: clicar no botão com e sem endereço direto.

- [ ] T024 [US3] **(BID)** Guardar `business_id`: `app/schemas/whatsapp_official.py`, `app/api/v1/endpoints/client_whatsapp_official.py`, `modules/whatsapp_official/application/official_connection.py`, `modules/whatsapp_official/domain/connection.py`, `modules/whatsapp_official/infrastructure/postgres_official_connection_repository.py`. *Testes em `tests/unit/test_whatsapp_official.py`: conecta com e sem o campo; valor não numérico → 422.*
- [ ] T025 [P] [US3] **(BID)** WEB: ler `business_id` em `src/lib/metaEmbeddedSignup.ts` e enviar em `src/hooks/useClientWhatsAppOfficial.ts` e `src/services/clientPortal.ts`. *Testes em `src/lib/metaEmbeddedSignup.test.ts`: com e sem o campo.*
- [ ] T026 [US3] **(BID)** Conexões antigas: consulta tolerante em `modules/whatsapp_billing/infrastructure/meta_billing_gateway.py`, salva quando achar. *Testes em `tests/unit/test_whatsapp_billing.py`: achou → direto; falhou → lista, sem mudar `payment_status`.*
- [ ] T027 [US3] WEB: botão, nome, identificação com copiar e orientação da lista em `src/components/whatsapp-billing/WhatsAppBillingCard.tsx`. *Testes em `WhatsAppBillingCard.test.tsx`: abre em nova aba com `noopener`; direto e lista; só aceita endereço `https://business.facebook.com/`.*

## Phase 6: US4 - Passo a passo (P2)

**Objetivo**: guia curto e ilustrado. **Teste independente**: abrir nos 3 idiomas.

- [ ] T028 [P] [US4] WEB: criar `src/components/whatsapp-billing/BillingGuideIllustrations.tsx` (SVG: lista em "Contas de mensagens", conta, "Adicionar forma de pagamento", janela do cartão), com dados fictícios. *Testes em `BillingGuideIllustrations.test.tsx`: cada desenho tem texto alternativo traduzido; só aparece o cartão "0000".*
- [ ] T029 [US4] WEB: criar `src/components/whatsapp-billing/BillingGuide.tsx` com as etapas, o alerta da conta de anúncios e o aviso de que cartão só no portfólio pode não bastar; textos em `src/i18n/locales/{pt-BR,en,es}/portal.json`. *Testes em `BillingGuide.test.tsx`: etapas e alerta nos 3 idiomas; mesmas chaves nos 3 arquivos; abre e fecha pelo teclado.*

## Phase 7: Fechamento

- [ ] T030 Revisar logs e respostas em `modules/whatsapp_billing/` (sem token, telefone ou texto). *Teste em `tests/unit/test_whatsapp_billing.py`: log de falha não traz o token.*
- [ ] T031 Passar ao usuário os comandos e o roteiro de `specs/027-meta-billing-card/quickstart.md` e corrigir o que falhar. *Testes: suítes completas do backend e do web, lint e tipos.*

## Dependências

- T001 → T007 em diante na US1. T002 decide as tarefas **(BID)**.
- T004 a T006 → todas as histórias.
- US1 → US2 (a rota mostra o aviso), US3 e US4 (o card).
- US2: T013 e T014 → T015 e T016 → T017 a T020 → T021 → T023.

## Em paralelo

- US1: T007 com T010. US2: T014 com T013; T022 a qualquer hora depois do T006. US3: T025 com T024. US4: T028 com a US2.

## Entrega

1. **MVP**: Fases 1 a 3 (31 tarefas no total; 12 até aqui).
2. US2, a parte maior e de mais risco.
3. US3 e US4 juntas, só no web se as **(BID)** saírem.
