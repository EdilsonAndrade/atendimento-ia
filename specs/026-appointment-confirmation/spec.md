# Feature Specification: Confirmação automática de agendamento pelo WhatsApp (EDI-141)

**Feature Branch**: `edilsonaandrade/edi-141-confirmacao-automatica-de` (backend e web)
**Created**: 2026-12-20
**Status**: Draft
**Input**: Linear EDI-141. O robô da D1 (PR #18) já está em produção com 1 lembrete fixo. Esta entrega leva ao modelo completo do ticket: vários lembretes, botões, segundo aviso, ação sem resposta, importação do Google Calendar, telas no portal e no admin.

## Decisões combinadas com o usuário (2026-12-20)

- Escopo = modelo completo do ticket (vários lembretes com template próprio, instruções pré-consulta, migration nova).
- Importar do Google Calendar os eventos que tenham telefone (`source = google_calendar`).
- Agenda única por tenant (`google_calendar_id`). `professional` vem do evento quando existir; várias agendas por profissional ficam para outro ticket.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Cliente liga e configura a confirmação no portal (Priority: P1)

Na aba **Agenda** do portal, a empresa liga a confirmação. Ela cadastra os lembretes (antecedência e template aprovado de cada um, com o que vai em cada variável), o segundo aviso, o prazo e a ação sem resposta (só avisar ou liberar a vaga), o horário de silêncio e as instruções pré-consulta.

**Independent Test**: salvar a configuração pelo portal e ler de volta pelo GET.

**Acceptance Scenarios**:

1. **Given** a função vem desligada, **When** o cliente abre a aba, **Then** vê a chave desligada e os valores padrão.
2. **Given** um template não aprovado (ou de outro tenant), **When** salva, **Then** recebe 422 com a mensagem do campo.
3. **Given** a antecedência fora de 30 min a 7 dias, lembretes repetidos, mais de 5 lembretes, prazo maior ou igual ao menor lembrete, ou número de variáveis diferente do template, **When** salva, **Then** recebe 422.
4. **Given** a chave ligada sem nenhum lembrete, **When** salva, **Then** recebe 422.

### User Story 2 - Lembretes saem na hora certa, uma vez só (Priority: P1)

O robô (loop da API) envia cada lembrete na antecedência configurada, fora do horário de silêncio. O mesmo lembrete nunca sai duas vezes.

**Acceptance Scenarios**:

1. **Given** lembretes de 48h e 2h e agendamento criado 3 dias antes, **When** o robô roda, **Then** sai um envio às 48h e outro às 2h.
2. **Given** o agendamento foi criado 30h antes, **When** o robô roda, **Then** o lembrete de 48h é pulado e só o de 2h sai.
3. **Given** o horário de envio cai no silêncio, **When** o robô roda, **Then** o envio fica para o fim do silêncio.
4. **Given** dois processos rodam o ciclo ao mesmo tempo, **Then** só um envia (claim atômico).
5. **Given** a função desligada, **Then** nenhum lembrete sai.
6. **Given** o contato com opt-out, **Then** nada sai.

### User Story 3 - Botões Confirmar / Remarcar / Cancelar (Priority: P1)

O template sai com payloads dos botões. O clique é tratado sem passar pela IA, exceto em Remarcar.

**Acceptance Scenarios**:

1. **Confirmar** → status `confirmed` e resposta curta de confirmação.
2. **Cancelar** → status `cancel_requested` e pergunta com botões "Sim, cancelar" / "Não, manter". "Sim" cancela no Google, manda o .ics de cancelamento e marca `cancelled`. A vaga entra no encaixe (EDI-142) no mesmo ciclo. "Não" marca `confirmed`.
3. **Remarcar** → status `reschedule_requested` e o clique segue para a IA, que conduz a remarcação na janela de 24h. Quando a IA cancela e cria o novo, o antigo vira `rescheduled`.
4. Clique de outro telefone, de agendamento de outro tenant ou de status que não permite a ação → não muda nada e responde que o agendamento já foi atualizado.

### User Story 4 - Sem resposta (Priority: P2)

1. Com `no_response_followup_minutes`, sai um segundo aviso X minutos depois do último lembrete sem resposta (uma vez só, antes do prazo).
2. No prazo (`no_response_deadline_minutes` antes do horário), quem recebeu pedido e não respondeu vira `no_response`, e a clínica recebe um e-mail.
3. Com `no_response_action = release_slot`, o agendamento também é cancelado no Google, o paciente é avisado e a vaga entra no encaixe no mesmo ciclo do robô, sem ação manual.

### User Story 5 - Eventos do Google Calendar (Priority: P2)

1. O ciclo lê os eventos da agenda do tenant (de agora até o maior lembrete + 1 dia). Eventos com telefone no título ou na descrição viram agendamentos `source = google_calendar` e recebem os mesmos lembretes.
2. Mudança de horário no Google atualiza o agendamento e zera os lembretes enviados.
3. Evento importado que sumiu do Google (apagado pela clínica) vira `cancelled`.
4. Eventos criados pela IA (já em `booking_records`) não são duplicados.

### User Story 6 - Lista de confirmações (Priority: P2)

Portal e admin listam os agendamentos do período com origem, paciente, telefone, horário, profissional, status e a última mensagem, com filtro por status.

### User Story 7 - Admin (Priority: P2)

No detalhe do tenant, o admin vê e edita a mesma configuração e a mesma lista.

## Requirements *(mandatory)*

- **FR-001**: Config por tenant, padrão desligado: `enabled`, `reminders[]` (`offset_minutes` 30–10080, `template_name` opcional, `template_variables[]`), `no_response_followup_minutes` (null ou 30–2880), `no_response_deadline_minutes` (0–2880, menor que o menor lembrete), `no_response_action` (`notify` | `release_slot`), `quiet_hours` (`HH:MM`), `pre_appointment_instructions` (até 1000 caracteres), `timezone`.
- **FR-002**: Template informado precisa existir e estar aprovado para o tenant. O idioma vem do template salvo.
- **FR-003**: Variáveis do template: uma chave por `{{n}}`, entre `nome`, `nome_completo`, `servico`, `empresa`, `profissional`, `data`, `hora`, `data_hora`, `instrucoes`. Se a lista não vier, ela é montada pelo número de variáveis do template.
- **FR-004**: Sem template ou fora da conexão oficial, o envio segue a D1: texto na janela de 24h, Evolution, ou e-mail com links.
- **FR-005**: Instruções pré-consulta vão no texto livre (bloco `presence_instructions_block`) e na variável `instrucoes`.
- **FR-006**: Todos os textos novos ficam em `system_prompts` (migration) com fallback local.
- **FR-007**: Idempotência por compare-and-set em `booking_records`.
- **FR-008**: Os endpoints antigos `/tenants/{id}/presence-settings` são substituídos pelos novos.
- **FR-009**: As telas seguem o i18n do web (pt-BR, en, es).
- **FR-010**: O aviso de vaga liberada vai para quem não respondeu, quase sempre fora da janela de 24h. Sai pelo template aprovado `release_template_name` (variáveis em `release_template_variables`, mesmas chaves da FR-003). Sem template, ou se o envio falhar, vai por e-mail; sem nenhum canal, o e-mail à empresa diz que o cliente não foi avisado.
- **FR-011**: Clique em botão de agendamento liberado por falta de confirmação responde que o horário foi cancelado e oferece outro (`presence_button_released`).
- **FR-012**: Por 3 dias depois da liberação, a IA recebe no prompt que aquele horário foi cancelado (`released_booking_context`), até o contato marcar outro. Ela não cita agendamentos mais antigos, não pede de novo nome, telefone e e-mail já cadastrados e oferece primeiro o mesmo horário, se ainda estiver livre.

## Success Criteria

- Os critérios de aceite do ticket passam nos testes unitários (`pytest tests/unit`) e no roteiro manual.
- Nenhum envio duplicado em ciclos concorrentes (teste com dublê).

## Fora do escopo

- Várias agendas por profissional.
- Mudar a lógica do encaixe (EDI-142). A vaga liberada entra pelo `list_freed` que já existe.
