# Implementation Plan: Confirmação automática de agendamento (EDI-141)

**Branch**: `edilsonaandrade/edi-141-confirmacao-automatica-de` · **Spec**: [spec.md](spec.md)

## Summary

Evoluir o módulo `modules/presence_confirmation` (D1), sem trocar o nome, para o modelo do ticket. As mudanças:

- Settings passam a ter uma lista de lembretes, segundo aviso, prazo, ação sem resposta, silêncio em `HH:MM` e instruções.
- Agenda: o estado por agendamento ganha `reminders_sent` e `followup_sent`. O claim atômico continua em `confirmation_requests_sent`.
- Botões: um `ButtonReplyHandler` registrado no `button_reply_router` (EDI-140).
- Google: um importador roda no começo de cada ciclo.
- API: rotas `/client/appointment-confirmation*` (portal) e `/tenants/{id}/appointment-confirmation*` (admin).
- Web: aba **Agenda** no portal e card no detalhe do tenant, os dois usando um componente único.

## Technical Context

Python 3.13 / FastAPI / psycopg 3 / Alembic · Next.js 16 / React / Jest / i18n próprio (`src/i18n/locales`).
Testes: `pytest tests/unit` (dublês em memória, sem banco) · `npm run lint`, `npx jest`, `npx tsc --noEmit`.

## Data model (migration `0023_appt_confirmation`, down `0022_results_panel`)

`tenant_presence_settings`:
- + `reminders JSONB NOT NULL DEFAULT '[]'`: `[{offset_minutes, template_name, template_language, template_variables[]}]`
- + `no_response_followup_minutes INT NULL`
- + `no_response_deadline_minutes INT NOT NULL DEFAULT 180`
- + `no_response_action VARCHAR(16) NOT NULL DEFAULT 'notify'` com CHECK `notify|release_slot`
- + `quiet_start_minute INT NOT NULL DEFAULT 0`, `quiet_end_minute INT NOT NULL DEFAULT 0` (minutos que somam à hora atual)
- + `pre_appointment_instructions TEXT NULL`
- Backfill: `reminders = [{lead_hours*60, meta_template_name, meta_template_language}]`, `followup = retry_hours*60`, `deadline = deadline_hours*60`.
- − `lead_hours`, `retry_hours`, `deadline_hours`. O downgrade recria a partir do primeiro lembrete.
- `quiet_start_hour`/`quiet_end_hour`, `timezone` e `meta_template_*` continuam: D2/D3/D4 usam `is_quiet` e o sender.

`booking_records`:
- + `source VARCHAR(16) NOT NULL DEFAULT 'agendamentos'` CHECK `agendamentos|google_calendar`
- + `professional TEXT NULL`, `reminders_sent INT NOT NULL DEFAULT 0`, `followup_sent BOOL NOT NULL DEFAULT false`
- `channel` CHECK aceita também `google_calendar`.
- `status` CHECK aceita também `cancelamento_solicitado` e `remarcacao_solicitada`.

`system_prompts` (textos novos, com fallback em `prompts/system_prompt_loader.py`):
`presence_instructions_block`, `presence_button_confirmed`, `presence_cancel_question`, `presence_cancel_yes_button`, `presence_cancel_no_button`, `presence_button_cancelled`, `presence_button_kept`, `presence_cancel_failed`, `presence_button_already`, `presence_slot_released`, `presence_slot_released_email_subject`, `presence_no_show_released_subject`, `presence_no_show_released_body`.

Mapeamento de status (interno → API): `agendado` (sem envio) → `scheduled`; `agendado` (com envio) → `sent`; `confirmado` → `confirmed`; `cancelamento_solicitado` → `cancel_requested`; `cancelado` → `cancelled`; `remarcacao_solicitada` → `reschedule_requested`; `remarcado` → `rescheduled`; `nao_confirmou` → `no_response`.

## Agenda (domain/schedule.py)

Os lembretes são ordenados da maior antecedência para a menor. O lembrete `i` é elegível se `created_at <= start - offset_i`. Ele vence em `outside_quiet(start - offset_i)`.

`next_action` devolve uma ação:
- `("expire")` a partir do prazo, se houve envio por algum canal;
- `("reminder", i)`: o último lembrete pendente já vencido (pula os atrasados);
- `("followup")`: `followup_minutes` depois do último envio, uma vez só, se nenhum lembrete pendente vencer antes.

O claim grava `reminders_sent = i+1` ou `followup_sent = true` no mesmo UPDATE. O `release_claim` desfaz isso.

## Contratos

### Portal (Bearer do portal)

- `GET /api/v1/client/appointment-confirmation/settings` → `SettingsBody`
- `PUT /api/v1/client/appointment-confirmation/settings` (corpo parcial aceito) → `SettingsBody` · `422 {detail}`
- `GET /api/v1/client/appointment-confirmations?from=AAAA-MM-DD&to=AAAA-MM-DD&status=` → `ConfirmationItem[]` (padrão: hoje até +14 dias, no fuso do tenant)

### Admin (`X-Admin-Key`)

- `GET|PUT /api/v1/tenants/{tenant_id}/appointment-confirmation/settings` · `GET /api/v1/tenants/{tenant_id}/appointment-confirmations` · `404` para tenant inexistente

```jsonc
// SettingsBody
{ "enabled": false,
  "reminders": [{ "offset_minutes": 2880, "template_name": "confirmacao_consulta", "template_variables": ["nome","empresa","data_hora"] }],
  "no_response_followup_minutes": 240, "no_response_deadline_minutes": 180,
  "no_response_action": "notify", "quiet_hours": { "start": "21:00", "end": "08:00" },
  "pre_appointment_instructions": null, "timezone": "America/Sao_Paulo" }
// ConfirmationItem
{ "appointment_id": 12, "source": "agendamentos", "patient_name": "Maria", "patient_phone": "5511999990000",
  "starts_at": "2026-12-22T14:00:00-03:00", "professional": null, "status": "sent", "last_message_at": "…" }
```

## Web (`C:\projects\interasisai-web`)

- `src/services/appointmentConfirmation.ts`: tipos e chamadas do portal (`/api/portal/...`) e do admin (`/api/admin/tenants/{id}/appointment-confirmation...`).
- `src/components/appointment-confirmation/AppointmentConfirmationManager.tsx`: formulário e lista, com uma prop `api` (portal ou admin).
- Portal: aba `agenda` em `ClientPortal.tsx`, allowlist em `clientPortalSession.ts` e `PUT` exportado no proxy `api/portal/[...path]`.
- Admin: proxy `src/app/api/admin/tenants/[tenantId]/appointment-confirmation/[[...rest]]/route.ts` e `.../appointment-confirmations/route.ts`, com card em `TenantDetails.tsx`.
- i18n em `portal.json` (pt-BR/en/es), na chave `appointmentConfirmation`.
