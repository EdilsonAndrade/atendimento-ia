# Contratos — EDI-140

## Objeto `Template`
```json
{
  "name": "confirmacao_consulta",
  "language": "pt_BR",
  "category": "UTILITY",
  "status": "APPROVED",
  "body": "Olá, {{1}}! Sua consulta com {{2}} está marcada para {{3}}.",
  "examples": ["Maria", "Dra. Ana", "12/01 às 14h"],
  "buttons": [{ "type": "QUICK_REPLY", "text": "Confirmar" }],
  "rejected_reason": null,
  "updated_at": "2026-12-09T12:00:00Z"
}
```

## Portal (Bearer do portal; tenant do token)
- `GET /api/v1/client/whatsapp-official/templates` → `200 { "templates": Template[], "synced": bool }`
  (`synced=false` quando a Meta não respondeu e a lista veio do cache). `404` sem WhatsApp Oficial conectado.
- `POST /api/v1/client/whatsapp-official/templates`
  body `{ name, language, category: "UTILITY"|"MARKETING", body, examples: string[], buttons?: [{ type: "QUICK_REPLY", text }] }`
  → `201 Template` (status `PENDING` ou o que a Meta devolver).
  `422` validação local (`detail` em pt-BR) ou recusa da Meta (`detail` com a mensagem da Meta);
  `409` nome+idioma já existe; `404` sem conexão; `502` Meta fora.
- `DELETE /api/v1/client/whatsapp-official/templates/{name}` → `204`; `404` sem conexão; `422` recusa da Meta; `502`.
- `GET /api/v1/client/whatsapp-official/template-suggestions` →
  `200 [{ key, title, name, language, category, body, examples, buttons }]`.

## Admin (`X-Admin-Key`)
- `GET /api/v1/tenants/{tenant_id}/whatsapp-templates` — igual ao portal.
- `POST /api/v1/tenants/{tenant_id}/whatsapp-templates` — igual ao portal.
- `DELETE /api/v1/tenants/{tenant_id}/whatsapp-templates/{name}` — igual ao portal.
- `GET /api/v1/whatsapp-template-suggestions` — igual ao portal.

## Webhook `POST /api/v1/webhook/whatsapp/meta`
- `field=message_template_status_update` → atualiza status/motivo pelo `message_template_id`.
- `messages` com `type=button` ou `interactive.button_reply` → histórico + IA (ou handler registrado).

## Serviço interno
`SendTemplateUseCase.execute(tenant_id, to, template_name, language, params: list[str], button_payloads: list[str] | None = None)`
— erros: `TemplateNotApprovedError`, `NotConnectedError`, `MetaRequestError`, `MetaUnavailableError`.
