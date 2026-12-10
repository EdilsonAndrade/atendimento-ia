# Research — EDI-140

## Graph API: templates
- **Decision**: `GET /{waba_id}/message_templates?fields=id,name,language,status,category,components,rejected_reason&limit=100`
  (paginado por `paging.next`); `POST /{waba_id}/message_templates` com
  `{name, language, category, components:[{type:"BODY", text, example:{body_text:[[...]]}}, {type:"BUTTONS", buttons:[{type:"QUICK_REPLY", text}]}]}`
  → `{id, status, category}`; `DELETE /{waba_id}/message_templates?name=X` (apaga todos os idiomas do nome).
- **Rationale**: endpoints oficiais; token da conexão (Embedded Signup) tem `whatsapp_business_management`.
- **Alternatives**: só cache local sem sincronizar — rejeitado (templates criados no Gerenciador da Meta sumiriam).

## Status
- **Decision**: guardar o status como a Meta manda (`APPROVED`, `PENDING`, `REJECTED`, `PAUSED`, `DISABLED`, `IN_APPEAL`…), texto livre; front mapeia os conhecidos e mostra o resto cru.
- Webhook `field=message_template_status_update`, `value={event, message_template_id, message_template_name, message_template_language, reason}`; `reason` "NONE" vira null.

## Envio
- **Decision**: `POST /{phone_number_id}/messages` `type=template` com
  `components:[{type:"body", parameters:[{type:"text", text}]}, {type:"button", sub_type:"quick_reply", index:"0", parameters:[{type:"payload", payload}]}]`.
  Payload opcional por botão para o EDI-141 identificar o agendamento.
- Fora da janela de 24h só template; a cobrança é da Meta (cartão da WABA). Recusa da Meta (ex.: sem
  forma de pagamento) volta como `MetaRequestError` com a mensagem dela.

## Clique em botão
- Botão de template chega como `type:"button"`, `button:{text, payload}`, `context:{id: wamid_original}`.
  Mensagem interativa chega como `type:"interactive"`, `interactive:{type:"button_reply", button_reply:{id, title}}`.
- **Decision**: os dois viram `ButtonReply(text, payload, context_message_id)`; dedup pelo `id` da mensagem (mesmo cache do webhook).

## Histórico do template enviado
- **Decision**: `conversation_messages` com `source=template`, `pending_context=true`.
- **Rationale**: a IA precisa saber o que foi enviado quando o contato responder; `source=ai` contaria no anti-loop.
