# Tasks — EDI-141 Confirmação automática de agendamento

Backend: `C:\projects\agendamento-ia` · Web: `C:\projects\interasisai-web`

## Phase 1: Setup

- [X] T001 Migration `migrations/versions/0023_appt_confirmation.py` (down `0022_results_panel`): colunas novas, backfill, CHECKs e textos em `system_prompts`
- [X] T002 Fallbacks dos textos novos em `prompts/system_prompt_loader.py`

## Phase 2: Foundational (domain)

- [X] T003 `domain/booking.py`: `Reminder`, novos campos de `PresenceSettings` + validação (`with_changes`), status novos, `source`/`professional`/`reminders_sent`/`followup_sent` em `BookingRecord`, mapeamento de status para a API
- [X] T004 `domain/schedule.py`: silêncio com minutos, `next_action` com vários lembretes, segundo aviso e prazo
- [X] T005 `domain/calendar_import.py`: extrair telefone, e-mail e nome de um evento do Google
- [X] T006 `domain/buttons.py`: payload `presence:<id>:<ação>` e classificação do botão pelo texto

## Phase 3: US2/US4 — Robô

- [X] T007 Ports + repositórios Postgres (claim com tipo do envio, `list_between`, `update_schedule`, `list_open_by_source`, settings JSONB)
- [X] T008 `run_presence_cycle.py`: lembrete i, segundo aviso, variáveis do template, instruções, expirar + `release_slot`
- [X] T009 Sender: template com payloads dos botões, parâmetros por variável, `send_buttons` interativo no gateway Meta

## Phase 4: US3 — Botões

- [X] T010 `application/button_handler.py` (`PresenceButtonHandler`) + registro no startup (`composition.register_button_handler`)
- [X] T011 `booking_lifecycle.py`: status novos em `_ACTIVE`

## Phase 5: US5 — Google Calendar

- [X] T012 `application/calendar_import.py` (`ImportCalendarBookingsUseCase`) + adapter `GoogleCalendarEventSource` (`list_events` também devolve `created`)

## Phase 6: US1/US6/US7 — API

- [X] T013 `app/api/v1/endpoints/appointment_confirmation.py` (portal + admin) e remoção de `/presence-settings` em `presence.py`; registro em `app/main.py`
- [X] T014 Testes `tests/unit/test_appointment_confirmation.py` e ajuste de `tests/unit/test_presence_confirmation.py`

## Phase 7: Web

- [X] T015 `src/services/appointmentConfirmation.ts`
- [X] T016 `src/components/appointment-confirmation/AppointmentConfirmationManager.tsx` + teste
- [X] T017 Portal: aba Agenda, allowlist, `PUT` no proxy + testes do allowlist
- [X] T018 Admin: proxies + card no `TenantDetails.tsx`
- [X] T019 i18n pt-BR/en/es

## Phase 8: Polish

- [X] T020 `pytest tests/unit` · `npm run lint` · `npx tsc --noEmit` · `npx jest`
- [X] T021 Agente de validação + roteiro manual (quickstart.md)
- [ ] T022 Atualizar o ticket EDI-141 no Linear com os endpoints finais

## Phase 9: Aviso de vaga liberada (teste real de 01/01/2027)

- [X] T023 Migration `0025_release_notice` + textos com fallback
- [X] T024 Aviso por template, e-mail reserva e alerta à empresa quando o cliente não é avisado (`run_presence_cycle.py`)
- [X] T025 Resposta ao clique em horário liberado e contexto para a IA
- [X] T026 `release_template_*` na API e campo no portal/admin
- [ ] T027 Rodar `pytest tests/unit`, `npm run lint`, `npx tsc --noEmit`, `npx jest` e o roteiro 9 do quickstart
