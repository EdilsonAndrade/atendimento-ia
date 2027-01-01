# Research: Cartão da Meta (EDI-161)

## R1. Como saber se há cartão

- **Decision** (2027-01-01, com o usuário), nesta ordem:
  1. `marketing_messages_onboarding_status` = `PENDING_VALID_PAYMENT_METHOD` → `missing`.
  2. `marketing_messages_lite_api_status` = `ONBOARDED` → `configured`.
  3. Modelo cobrado e entregue pela mesma conta, sem recusa por pagamento posterior → `configured` (dado da US2).
  4. Qualquer outra coisa → `unknown`.
- **Rationale**: a [referência da conta](https://developers.facebook.com/docs/graph-api/reference/whats-app-business-account/) diz que `ONBOARDED` no campo `lite` exige "a valid payment method attached", termos de marketing aceitos e conta de anúncios ligada. Por isso ele prova que há cartão, mas a ausência dele não prova que falta. No campo novo, `ONBOARDED` não cita pagamento e não serve de prova.
- **Consultas separadas**: a Meta anunciou que vai retirar o campo `lite`; pedir um campo inexistente derruba a consulta inteira. Cada campo vai numa chamada, em paralelo, e a falha de uma não estraga a outra.
- **Descartado, T001 (2027-01-01)**: `primary_funding_id` → 400, código 10: "This action requires that the Business that owns this App is a Business Solution Provider for WhatsApp". Somos Tech Provider.
- **Validado**: a conta com cartão devolve `lite` = `ONBOARDED`. **T032 (2027-01-01)**: o campo novo responde com o nosso acesso (200, `ONBOARDED`), então `missing` fica na entrega. Ainda não vimos `PENDING_VALID_PAYMENT_METHOD` numa conta real sem cartão.
- **Não documentado**: se o valor muda quando o cartão é removido. O aviso de recusa cobre esse caso.
- **Alternatives**: `health_status` (não fala de pagamento); não detectar (não mostra quem já tem cartão).

## R2. Endereço direto

- **Decision**: `https://business.facebook.com/latest/billing_hub/accounts/details/?asset_id={waba_id}`.
- **Rationale**: `asset_id` é o `waba_id` que já guardamos. **T002 (2027-01-01)**: abre a conta certa sem `payment_account_id` e sem `business_id`, inclusive em janela anônima depois do login. Testado numa só conta; a Meta não documenta o endereço.
- **Se o endereço mudar**: o passo a passo ensina o caminho pela lista (`https://business.facebook.com/latest/billing_hub/accounts/`) com nome e identificação. A lista abre em "Contas de anúncios" e o endereço não muda com a aba: precisa da etapa "Contas de mensagens".

## R3. De onde vem o `business_id`

- Retirado: o T002 mostrou que ele não é necessário.

## R4. Recusa por pagamento

- **Decision**: código `131042` = pagamento ([Error codes](https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes/)). Vale na resposta do envio e no aviso de entrega, porque a Meta diz que os erros podem vir pelos dois caminhos. `131031` (conta bloqueada) e os demais ficam fora.
- `MetaRequestError` ganha `code`; `DeliveryStatus` ganha `error_codes`, `timestamp` e `billable`.
- Observação: 131042 também cobre linha de crédito, moeda e fuso da conta. O texto do aviso diz "problema de pagamento", não "falta o cartão".

## R5. Ligar a recusa à mensagem

- **Decision**: guardar o id que a Meta devolve no envio (`messages[0].id`), hoje descartado, com a origem da mensagem.
- **Corrida**: a recusa pode chegar antes de gravarmos o envio. A recusa é gravada sempre; ao gravar o envio, o sistema confere se já há recusa para aquele id e a aplica.
- **Alternatives**: `biz_opaque_callback_data` com a origem dentro (dispensa tabela, mas não resolve fim do aviso nem histórico).

## R6. Fim do aviso

- **Decision**: some quando uma mensagem `template`, enviada depois da recusa e da mesma conta, estiver entregue **e** cobrada. Cobrada = `pricing.billable`; se o campo sumir (a Meta anunciou que vai remover), `pricing.type == "regular"`.
- `pricing` vem no `sent` **ou** no `delivered`/`read` ([status webhook](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status)), então os dois dados são acumulados na linha do envio.
- Sem informação de cobrança, o aviso continua: é melhor avisar a mais que esconder o problema.

## R7. Lembrete por e-mail depois da recusa

- **Decision**: o webhook só marca o agendamento; o robô de lembretes, que já roda em ciclos, manda o e-mail.
- **Rationale**: reaproveita links assinados, silêncio, prazo e nova tentativa se o servidor de e-mail falhar, sem trabalho pesado no webhook (Princípio V).
