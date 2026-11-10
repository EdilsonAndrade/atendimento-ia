# Plano — 020 Convite de agenda por e-mail

## Stack
Python (FastAPI + LangGraph), `smtplib` (stdlib) com as mesmas env vars `SMTP_*` já usadas pelo
`SmtpEmailSender`, Google Calendar API v3, Alembic. Sem dependência nova: o `.ics` é gerado à mão
(RFC 5545: CRLF, escape de texto, dobra de linha em 75 octetos, horários em UTC).

## Decisões
- **`.ics` por e-mail em vez de attendee no Google**: funciona com qualquer provedor, não exige
  Workspace/Domain-Wide Delegation e o convite sai da InterasisAI.
- **E-mail estruturado `multipart/mixed`** → `multipart/alternative` (`text/plain` +
  `text/calendar; method=REQUEST|CANCEL`) + anexo `invite.ics`. É o formato que Gmail e Outlook
  reconhecem como convite.
- **`UID` estável**: Google → `<event_id>@<domínio>`; fallback interno → `agendamento-<id>@<domínio>`.
  REQUEST com `SEQUENCE:0`, CANCEL com `SEQUENCE:1`.
- **Onde fica o e-mail do cliente para o cancelamento**: Google → `extendedProperties.private` do
  evento (lido com `events.get` antes de apagar); fallback interno → tabela `agendamentos`
  (`UPDATE ... RETURNING`).
- **Prompt**: nova chave global `booking_invite_rule` em `system_prompts` (migration +
  fallback em `prompts/system_prompt_loader.py`), anexada no nó operacional junto com a
  `booking_integrity_rule` quando o tenant tem tools de agendamento.

## Estrutura
```
modules/booking_invite/
  domain/ics_builder.py              # build_ics(...) puro
  infrastructure/smtp_invite_sender.py  # envia o e-mail com o .ics (nunca lança)
  application/booking_invite_service.py # send_invite / send_cancellation → InviteResult
modules/google_calendar/google_calendar_service.py  # create_event(private_properties), get_event
modules/agendamento/tools/google_calendario/agenda_tool.py   # cliente_nome/cliente_email + convite
modules/agendamento/tools/google_calendario/delete_agenda_tool.py  # CANCEL
modules/agendamento/booking_tools.py / delete_agenda_tool.py  # fallback interno
prompts/system_prompt_loader.py      # carregar_booking_invite_rule
app/schemas/system_prompts.py        # nova chave no Literal
modules/ia/agent_graph.py            # anexa a regra
migrations/versions/0017_booking_invite_rule.py
```

## Variáveis de ambiente
Reaproveita `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`,
`SMTP_FROM`. Recomendado `SMTP_FROM="InterasisAI <agenda@seu-dominio>"`.
