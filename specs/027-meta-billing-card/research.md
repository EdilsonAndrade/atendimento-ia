# Research: Cartão da Meta (EDI-161)

## R1. Como saber se há cartão

- **Decision**: ler `primary_funding_id` da conta do WhatsApp (`GET /{waba_id}?fields=id,name,primary_funding_id`). Presente = `configured`; resposta 200 com o `id` certo e sem o campo = `missing`; qualquer outra coisa = `unknown`.
- **Rationale**: a Meta documenta: "If `primary_funding_id` is absent, the Messaging account has no payment method attached and cannot send paid messages" ([Managing messaging accounts](https://developers.facebook.com/documentation/business-messaging/whatsapp/account-model-evolution/messaging/)).
- **Risco**: a página usa `<MESSAGING_ACCOUNT_ID>` e não cita a permissão nem o nosso tipo de acesso (Tech Provider). **Validação T001**, antes do código: a conta da InterasisAI tem cartão, então precisa voltar `configured`. Se vier sem o campo, a ausência não é confiável: `missing` sai da entrega e vira `unknown`, e a decisão volta ao usuário.
- **Alternatives**: `health_status` (a documentação não traz exemplo de pagamento); deduzir só pelas recusas (não atende quem ainda não enviou).

## R2. Endereço direto

- **Decision**: `https://business.facebook.com/latest/billing_hub/accounts/details/?asset_id={waba_id}&business_id={business_id}`. Sem `business_id`: lista `https://business.facebook.com/latest/billing_hub/accounts/`.
- **Rationale**: endereço visto numa conta real em 2026-12-31. `asset_id` é o `waba_id` que já guardamos. `payment_account_id` não é conhecido por nós e fica de fora. A Meta não documenta o endereço.
- **Validação T002** (usuário, no navegador): abrir sem `payment_account_id` e também sem `business_id`. Se abrir só com `asset_id`, a coluna `business_id` e as tarefas marcadas (BID) saem do plano.
- A lista abre em "Contas de anúncios" e o endereço não muda com a aba: o passo a passo precisa da etapa "Contas de mensagens".

## R3. De onde vem o `business_id`

- **Decision**: conexões novas: ler `business_id` do evento final da janela da Meta, como campo opcional. Conexões antigas: uma consulta tolerante a `owner_business_info`; se falhar, usa a lista.
- **Rationale**: os dois são opcionais porque não achamos confirmação nas páginas lidas (a referência da conta não lista `owner_business_info`). A consulta é separada da R1 para uma falha aqui não estragar a situação do cartão.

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
