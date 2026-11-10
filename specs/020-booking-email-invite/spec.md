# 020 — Convite de agenda por e-mail para o cliente final

Branch: `020-booking-email-invite` (sem issue no Linear)

## Problema
O agendamento feito pelo chat grava o evento apenas na agenda do prestador (Google Calendar do
tenant, via service account). O cliente que agendou não recebe nada na agenda dele. A service
account não pode convidar participantes sem Domain-Wide Delegation, então adicionar o cliente
como attendee no Google não resolve.

## Comportamento
| Situação | O que acontece |
|---|---|
| Cliente agenda pelo chat e informou e-mail | Evento criado na agenda do prestador (como hoje) **e** e-mail da InterasisAI com convite iCalendar (`.ics`, `METHOD:REQUEST`) enviado ao cliente. Gmail, Outlook, Apple Mail etc. mostram o convite com a opção de adicionar à agenda. |
| Cliente agenda sem informar e-mail | Agendamento feito normalmente, sem convite. A IA não diz que enviou convite. |
| E-mail inválido ou falha de SMTP | Agendamento **não** é desfeito. O resultado da tool informa que o convite não foi enviado; a IA não promete convite. |
| Cliente cancela pelo chat | Evento removido da agenda do prestador **e** e-mail de cancelamento (`METHOD:CANCEL`, mesmo `UID`) enviado: o evento some/aparece cancelado na agenda do cliente. |
| Cliente remarca pelo chat | A remarcação já é feita como cancelar + agendar: o cliente recebe o cancelamento do horário antigo e o convite do novo. |

Vale para os dois backends de agendamento: Google Calendar do tenant (`agendar_horario` /
`cancelar_evento_google`) e fallback interno (`confirmar_agendamento` / `cancelar_agendamento`).
Vale para qualquer canal que use o agente (site, WhatsApp).

## Requisitos
- **FR-001** `agendar_horario` aceita `cliente_nome` e `cliente_email` (opcionais).
- **FR-002** Com e-mail válido, após criar o evento, enviar o convite `.ics` ao cliente. O `UID` do
  convite é estável e derivado do evento (`<event_id>@<domínio do remetente>`).
- **FR-003** Nome e e-mail do cliente ficam gravados no evento do Google
  (`extendedProperties.private`) para o cancelamento saber a quem avisar.
- **FR-004** No cancelamento, enviar `METHOD:CANCEL` com o mesmo `UID` e `SEQUENCE` maior.
- **FR-005** Falha no envio do convite nunca derruba nem desfaz o agendamento/cancelamento.
- **FR-006** O resultado da tool diz se o convite foi enviado (e para qual e-mail) ou não.
- **FR-007** A instrução para a IA (coletar nome, telefone e e-mail antes de agendar; passar o
  e-mail na tool; avisar o cliente do convite só quando a tool confirmar) é um system prompt
  global `booking_invite_rule`, editável no Painel Admin, semeado por migration. Fallback local
  só se a linha não existir/banco indisponível.
- **FR-008** Remetente: `SMTP_FROM` (ex.: `InterasisAI <agenda@interasis.ai>`), que também é o
  `ORGANIZER` do convite.

## Fora de escopo
- Processar respostas (aceitar/recusar) do cliente ao convite.
- Lembretes por e-mail.
- Texto do e-mail editável por tenant (o texto é fixo e curto; o que é prompt de IA fica no banco).

## Endpoints
Nenhum endpoint novo. A nova chave aparece no endpoint já existente de system prompts do admin:
- `GET /api/v1/system-prompts` — passa a listar `booking_invite_rule`.
- `PUT /api/v1/system-prompts/booking_invite_rule` — body `{"conteudo": "..."}`, mesmo contrato
  das demais chaves.

Front-end: nenhuma alteração obrigatória (a tela de system prompts lista as chaves vindas da API).

## Banco — `0017_booking_invite_rule`
- Insere a linha `booking_invite_rule` em `system_prompts` (`ON CONFLICT DO NOTHING`).
