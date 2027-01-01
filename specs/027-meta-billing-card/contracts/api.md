# Contratos: Cartão da Meta (EDI-161)

## Situação do pagamento

- Portal (Bearer do portal): `GET /api/v1/client/whatsapp-official/billing`
- Admin (`X-Admin-Key`): `GET /api/v1/tenants/{tenant_id}/whatsapp-official/billing`

`200` (igual nos dois):

```json
{
  "payment_status": "configured",
  "account_name": "Clínica Exemplo",
  "account_id": "000000000000000",
  "billing_url": "https://business.facebook.com/latest/billing_hub/accounts/details/?asset_id=000000000000000&business_id=111111111111111",
  "billing_url_is_direct": true,
  "last_payment_failure_at": null
}
```

| Campo | Valores |
|---|---|
| `payment_status` | `configured`, `missing`, `unknown` |
| `account_name` | nome na Meta; sem consulta, o nome verificado salvo; ou `null` |
| `billing_url_is_direct` | `false` = abre a lista de contas (acréscimo ao ticket: o front mostra a etapa "Contas de mensagens") |
| `last_payment_failure_at` | ISO 8601 da última recusa **em aberto**, ou `null` |

Erros `{"detail": "..."}`: `401` sem login ou chave inválida · `404` tenant inexistente (admin) ou sem WhatsApp Oficial conectado. Meta fora do ar **não** é erro: `200` com `unknown`.

```bash
curl -H "Authorization: Bearer $TOKEN" $API/api/v1/client/whatsapp-official/billing
curl -H "X-Admin-Key: $ADMIN_API_KEY" $API/api/v1/tenants/clinica/whatsapp-official/billing
```

## Alterado

- `POST /api/v1/client/whatsapp-official/connect`: aceita `business_id` opcional (só dígitos, até 32). **(BID)**
- `POST /api/v1/webhook/whatsapp/meta`: `503` se falhar ao gravar um aviso de entrega e nada mais foi enfileirado (a Meta reenvia). Nos outros casos continua `200`.

## Tela

| Situação | Portal | Admin |
|---|---|---|
| `configured`, sem recusa | "Cartão cadastrado" | igual, só leitura |
| `missing` | "Falta cadastrar o cartão", botão, nome e identificação, passo a passo | situação, nome e identificação |
| `unknown` | "Não foi possível verificar o cartão", tentar de novo, botão | situação |
| recusa em aberto (qualquer situação) | aviso com a data, botão | aviso com a data |

Web: `/api/portal/client/whatsapp-official/billing` (allowlist) e `/api/admin/tenants/{tenantId}/whatsapp-official/billing` (proxy novo).
