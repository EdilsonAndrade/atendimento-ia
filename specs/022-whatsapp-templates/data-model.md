# Data model — EDI-140

## whatsapp_message_templates
| coluna | tipo | nota |
|---|---|---|
| id | uuid PK | default gen_random_uuid() |
| tenant_id | uuid NOT NULL | FK tenants(id) ON DELETE CASCADE |
| meta_template_id | text NULL | id na Meta; índice único parcial |
| name | text NOT NULL | `^[a-z0-9_]+$` |
| language | text NOT NULL | ex.: `pt_BR` |
| category | text NOT NULL | UTILITY / MARKETING (Meta pode recategorizar) |
| status | text NOT NULL | default `PENDING` |
| body | text NOT NULL | com `{{n}}` |
| examples | text[] NOT NULL | default `{}` |
| buttons | jsonb NOT NULL | `[{type, text}]`, default `[]` |
| rejected_reason | text NULL | |
| created_at / updated_at | timestamptz | |

Único: `(tenant_id, name, language)`.

## whatsapp_template_suggestions
| coluna | tipo | nota |
|---|---|---|
| key | text PK | `appointment_confirmation`, `appointment_reminder`, `early_slot_offer` |
| title | text | rótulo na tela |
| name | text | nome sugerido do template |
| language | text | `pt_BR` |
| category | text | UTILITY |
| body | text | |
| examples | text[] | |
| buttons | jsonb | |
| sort_order | int | |
| active | boolean | default true |

Seeds (texto editável depois por SQL/admin):
- **appointment_confirmation**: "Olá, {{1}}! Sua consulta com {{2}} está marcada para {{3}}. Podemos confirmar sua presença?" — exemplos `Maria`, `Dra. Ana`, `12/01 às 14h` — botões Confirmar / Remarcar / Cancelar.
- **appointment_reminder**: "Olá, {{1}}! Lembrete: sua consulta é {{2}}, em {{3}}. Qualquer imprevisto, é só responder aqui." — exemplos `Maria`, `amanhã às 14h`, `Rua das Flores, 100` — botões Confirmar / Remarcar.
- **early_slot_offer**: "Olá, {{1}}! Abriu um horário antes do seu: {{2}}. Quer antecipar sua consulta?" — exemplos `Maria`, `hoje às 16h` — botões Quero antecipar / Manter meu horário.

## Transições de status
`PENDING → APPROVED | REJECTED`; `APPROVED → PAUSED | DISABLED`; `PAUSED → APPROVED`. Fonte: webhook e sincronização ao listar.
