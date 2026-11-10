# Tasks — 020 Convite de agenda por e-mail

- [x] T001 `modules/booking_invite/domain/ics_builder.py` — gerar VCALENDAR REQUEST/CANCEL (RFC 5545)
- [x] T002 `modules/booking_invite/infrastructure/smtp_invite_sender.py` — e-mail multipart com `text/calendar` + anexo
- [x] T003 `modules/booking_invite/application/booking_invite_service.py` — validação de e-mail, UID, `InviteResult`
- [x] T004 `GoogleCalendarService.create_event(private_properties=...)` e `get_event(...)`
- [x] T005 `agendar_horario`: campos `cliente_nome`/`cliente_email`, grava no evento, envia convite, informa no retorno
- [x] T006 `cancelar_evento_google`: lê o evento, apaga, envia CANCEL
- [x] T007 Fallback interno: `confirmar_agendamento` envia convite real; `cancelar_agendamento` envia CANCEL
- [x] T008 Migration `0017_booking_invite_rule` + fallback `carregar_booking_invite_rule` + chave no schema
- [x] T009 `agent_graph.operational_node` anexa `booking_invite_rule` quando há tools de agendamento
- [x] T010 Testes unitários: `tests/unit/test_booking_invite.py`
- [x] T011 Test Guide no `quickstart.md`
