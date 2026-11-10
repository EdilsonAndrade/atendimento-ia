# Test Guide — 020 Convite de agenda por e-mail

## Pré-requisitos
- `.env` com `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS` e
  `SMTP_FROM="InterasisAI <agenda@seu-dominio>"`.
- Tenant com `scheduling_enabled = true` e `google_calendar_id` configurado.

## 1. Migration
```bash
alembic upgrade head
```
```sql
SELECT prompt_key, titulo FROM public.system_prompts WHERE prompt_key = 'booking_invite_rule';
```
Espera-se 1 linha.

## 2. Testes unitários
```bash
pytest tests/unit/test_booking_invite.py tests/unit/test_system_prompt_loader_fallback.py modules/agendamento/tools/google_calendario/test_calendar_tools_logging.py -v
```

## 3. Agendamento pelo chat (site)
1. Abra o chat do site do tenant.
2. Peça um agendamento ("quero marcar um corte amanhã às 15h").
3. A IA deve pedir nome, telefone e e-mail (só o que faltar). Informe um Gmail ou Outlook seu.
4. Confirme. A resposta deve dizer que o convite foi enviado para o seu e-mail.
5. Confira:
   - A agenda do prestador (Google Calendar do tenant) tem o evento.
   - A caixa de entrada recebeu "Convite: ..." da InterasisAI, com o card "Adicionar à agenda"
     (Gmail) / "Aceitar" (Outlook). Ao adicionar, o evento aparece na sua agenda.
   - Log do backend: `[CALENDAR_CREATE_OK]` seguido de `[BOOKING_INVITE_OK] ... method=REQUEST`.

## 4. Cancelamento / remarcação
1. No mesmo chat: "quero cancelar meu agendamento".
2. Confirme. A resposta deve dizer que o evento será removido da sua agenda.
3. Confira o e-mail "Cancelado: ..." e que o evento sumiu ou aparece como cancelado na sua agenda.
   Log: `[BOOKING_INVITE_OK] ... method=CANCEL`.
4. Remarcação = cancelamento do antigo + convite do novo horário (dois e-mails).

## 5. Falhas (não podem quebrar o agendamento)
- Sem SMTP configurado: o agendamento é feito, o log mostra
  `[BOOKING_INVITE_SKIP] motivo=smtp_nao_configurado` e a IA **não** diz que enviou convite.
- E-mail inválido (ex.: `ana@`): o agendamento é feito e a IA pede para confirmar o e-mail.

## 6. Editar a regra no Painel Admin
```bash
curl -X PUT "$API/api/v1/system-prompts/booking_invite_rule" \
  -H "Content-Type: application/json" \
  -d '{"conteudo": "BOOKING INVITE RULE (CRITICAL): ..."}'
```
Ou pela tela de System Prompts do admin (a chave nova aparece na lista).
