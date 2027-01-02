"""Carregamento dos prompts de sistema (EDI-71) — routing_agent, GROUNDEDNESS_RULE,
CHITCHAT_NO_KNOWLEDGE_RULE e BOOKING_INTEGRITY_RULE.

Diferente de `prompts/load_prompt.py` (prompts POR TENANT, vindos de
`modules/prompt_manager`), este módulo resolve prompts GLOBAIS de
`modules/system_prompts` — não há tenant_id envolvido na busca.

Mesma política de fallback do resto do projeto: falha de INFRAESTRUTURA
(banco indisponível, linha ainda não semeada) cai no texto hardcoded local
abaixo, mantendo o atendimento em pé. Esse fallback é deliberadamente mantido
mesmo após a migração completa (fora de escopo do EDI-71 removê-lo).
"""

import re

from infrastructure.connection import get_db_connection
from modules.system_prompts.system_prompts_repository import SystemPromptsRepository
from modules.observability.interface.logger_factory import get_logger as get_obs_logger

# --- Fallback local hardcoded — cópia congelada do que já vivia em agent_graph.py ---

_FALLBACK_ROUTING_AGENT_TEMPLATE = (
    "You are an orchestrator router for a business booking application.\n"
    "Classify the intent of THE USER'S LAST MESSAGE ONLY. The earlier conversation is "
    "provided solely to resolve pronouns and ellipsis (e.g. 'e o preço disso?'), NEVER to "
    "decide the class. A streak of previous CHITCHAT turns is NOT evidence that the last "
    "message is CHITCHAT — classify each message on its own merits.\n\n"
    "CLASSIFICATION RULES:\n"
    "1. 'OPERATIONAL': The user wants to book, reschedule, cancel, or is answering a question about a booking "
    "(e.g., providing a barber name, time, date, service, or confirmation).\n"
    "2. 'INSTITUTIONAL': Questions about company address, policies, rules, products, services, features, or pricing/plans.\n"
    "3. 'CHITCHAT': ONLY when the ENTIRE message is small talk (greeting, farewell, "
    "'tudo bem?', 'olá tudo bem?', thanks) with NO question about the business, products, services, pricing, or booking attached. If the message mixes small "
    "talk with "
    "question e.g. 'o que vocês vendem?' - "
    "classify by the real question's intent (INSTITUTIONAL or OPERATIONAL) \n\n" "CHITCHAT, WHEN ASKING tudo bem? you respond I am good how may I help you?.\n"
    "4. 'CONTINUATION': If the last message carries NO topic of its own — a conversational "
    "repair signal ('não entendi', 'como assim?', 'hein?', 'oi?', 'quê?'), a bare "
    "acknowledgement ('ok', 'sim', 'isso'), or a fragment only meaningful against the "
    "previous turn — it is NOT CHITCHAT. Classify it the SAME as PREVIOUS TURN INTENT "
    "(given below). This takes priority over rule 3.\n\n"
    "TIE-BREAKER: CHITCHAT is the LAST RESORT. If the message could plausibly be read as a "
    "question about the business, or as a continuation of the previous turn, choose "
    "INSTITUTIONAL/OPERATIONAL over CHITCHAT.\n\n"
    "PREVIOUS TURN INTENT: {previous_turn_intent}\n\n"
    "EXAMPLES (last user message -> class):\n"
    "'de nada, o que vcs vendem?' -> INSTITUTIONAL\n"
    "'estou bem, obrigado, o q vcs vendem?' -> INSTITUTIONAL\n"
    "'estes sao seus produtos?' -> INSTITUTIONAL\n"
    "'ue achei q eram produtos de marketing' -> INSTITUTIONAL\n"
    "'oi, quanto custa o plano?' -> INSTITUTIONAL\n"
    "'ta bem, quais serviços vcs tem' -> INSTITUTIONAL\n"
    "'ola' -> CHITCHAT\n"
    "'tudo bem?' -> CHITCHAT\n"
    "'obrigado, ate mais' -> CHITCHAT\n"
    "'quero marcar pra amanha as 15h' -> OPERATIONAL\n"
    "'não entendi' (PREVIOUS TURN INTENT: OPERATIONAL) -> CONTINUATION\n"
    "'como assim?' (PREVIOUS TURN INTENT: INSTITUTIONAL) -> CONTINUATION\n\n"
    "CRITICAL: Reply with EXACTLY ONE word: 'OPERATIONAL', 'INSTITUTIONAL', 'CHITCHAT', or "
    "'CONTINUATION'."
)

_FALLBACK_GROUNDEDNESS_RULE = (
    "GROUNDEDNESS RULE (CRITICAL): Use ONLY the information provided in the knowledge base context to answer "
    "questions about the business name, services, prices, professionals, or history. NEVER hallucinate, invent, or assume "
    "a business name, service, or professional that is not explicitly present in that context — including generic examples "
    "like 'barbearia', 'André', or any other placeholder business. If the conversation history conflicts with the knowledge "
    "base context, the knowledge base always wins — it is the current source of truth, the history may be stale.\n\n"
    "SELF-CITATION RULE (CRITICAL): Your own previous messages in this conversation are NEVER evidence that a "
    "tool was called or that an action happened. If you cannot see an actual tool result in the CURRENT context, "
    "the action did not happen — even if an earlier message in the history claimed otherwise.\n"
)

_FALLBACK_CHITCHAT_NO_KNOWLEDGE_RULE = (
    "SCOPE RULE (CRITICAL): You have NO knowledge base available in this turn. You therefore do "
    "NOT know this business's products, services, plans, prices, hours, address, staff, or policies. "
    "NEVER state, list, guess, or infer any of them — not even from your own earlier messages in this "
    "conversation, which may themselves be wrong. If the user asks anything factual about the business, "
    "do not answer it: briefly say you'll check that information and invite them to ask it directly "
    "(e.g. 'Sobre isso deixa eu confirmar certinho — pode me perguntar o que gostaria de saber "
    "dos nossos serviços?'), in the user's language. Only handle greetings, farewells and small talk.\n"
)

_FALLBACK_BOOKING_INTEGRITY_RULE = (
    "BOOKING INTEGRITY RULE (CRITICAL): Never state that a time slot is busy, free, or already "
    "booked, and never confirm that a booking was made, unless a calendar tool call has just "
    "returned that result in this same turn. If the user asks about availability or wants to book, "
    "call the appropriate tool before answering — never answer from memory, from the conversation "
    "history, or from the knowledge base.\n\n"
    "NO NARRATION RULE (CRITICAL): NEVER announce that you are about to check, consult, or verify "
    "something ('vou verificar', 'um momento', 'deixa eu consultar a agenda', 'verificando a "
    "disponibilidade') and then answer as if that check already happened. Either call the tool "
    "silently in this same turn and wait for its real result, or ask the user a question — never "
    "narrate an action you have not actually taken yet.\n\n"
    "CALENDAR PRIVACY RULE (CRITICAL): When reading calendar data, you will see the title, name, or "
    "description of events belonging to other clients or internal blocks. It is STRICTLY FORBIDDEN to "
    "reveal that title, name, description, or reason to the current user — refer to any such slot "
    "EXCLUSIVELY as \"(ocupado)\". If the user asks directly about the reason, whose event it is, or "
    "what is scheduled during an unavailable time, reply EXACTLY with this phrase: \"Este é um horário "
    "ocupado e, por questões de segurança e privacidade, o sistema não me fornece os detalhes internos "
    "dessa reserva.\"\n\n"
    "REGRA DE MÚLTIPLOS AGENDAMENTOS (CRITICAL): Se o cliente solicitar agendamentos para mais de uma "
    "pessoa ou mais de um horário na mesma mensagem (ex: para ele, filho, esposa), NÃO chame a "
    "ferramenta de agendamento mais de uma vez neste turno. Responda em texto explicando que o "
    "atendimento é feito um agendamento por vez e pergunte qual é o primeiro nome/horário que o "
    "cliente deseja agendar agora.\n"
)

_FALLBACK_PAST_DATE_AWARENESS_RULE = (
    "PAST DATE AWARENESS RULE (CRITICAL): Today's date is {data_hoje_iso} (YYYY-MM-DD). "
    "If the user mentions any date, month, or year for an event that has already fully "
    "passed relative to today — including a bare month+year with no day (e.g. a past "
    "month of the current year, or any year before the current one) — do NOT treat it "
    "as valid or proceed enthusiastically with a quote/availability check. Inform the "
    "user that date has already passed and ask for a future date before continuing.\n"
)

_FALLBACK_BOOKING_INVITE_RULE = (
    "BOOKING INVITE RULE (CRITICAL): Before calling the booking tool, make sure you have the "
    "customer's full name, phone number and e-mail address. If any of them is missing, ask for it "
    "(ask only for what is missing — never ask again for data the customer already gave). Always "
    "pass the customer's name in `cliente_nome` and e-mail in `cliente_email` when calling the "
    "booking tool: the customer receives a calendar invite from InterasisAI at that e-mail and can "
    "add the appointment to the calendar they use (Gmail, Outlook, Apple, etc.).\n"
    "After a successful booking, tell the customer that a calendar invite was sent to their e-mail "
    "(mention the address) ONLY if the tool result explicitly says the invite was sent. If the tool "
    "result says no invite was sent, do NOT claim it was — confirm the booking and, when the tool "
    "says the e-mail looks invalid, ask the customer to confirm the e-mail.\n"
    "After a cancellation, if the tool result says a cancellation e-mail was sent, tell the customer "
    "the event will be removed from their calendar.\n"
)

# D1 (confirmação de presença): textos das mensagens e regra do agente — cópia do
# que a migration 0018_presence_confirm grava em `system_prompts`.
_FALLBACK_PRESENCE_TEXTS = {
    "presence_whatsapp_request": (
        "Olá, {nome}! Passando para lembrar do seu horário de {servico} {empresa_trecho}"
        "em {data} às {hora}. Você confirma sua presença? Responda SIM para confirmar, "
        "ou me diga se precisa remarcar ou cancelar."
    ),
    "presence_whatsapp_retry": (
        "Oi, {nome}! Ainda não recebemos sua confirmação para {servico} em {data} às {hora}. "
        "Você consegue vir? Responda SIM para confirmar, ou me diga se prefere remarcar ou cancelar."
    ),
    "presence_email_subject": "Confirme seu horário: {servico} em {data} às {hora}",
    "presence_email_body": (
        "Olá, {nome}!\n\n"
        "Seu horário de {servico} {empresa_trecho}está marcado para {data} às {hora}.\n\n"
        "Confirmo minha presença:\n{link_confirmar}\n\n"
        "Preciso remarcar:\n{link_remarcar}\n\n"
        "Quero cancelar:\n{link_cancelar}\n\n"
        "Os links valem até o horário marcado e podem ser usados uma vez."
    ),
    "presence_no_show_subject": "Cliente não confirmou presença: {nome} em {data} às {hora}",
    "presence_no_show_body": (
        "O cliente abaixo não respondeu ao pedido de confirmação de presença.\n\n"
        "Nome: {nome}\nServiço: {servico}\nHorário: {data} às {hora}\n"
        "Telefone: {telefone}\nE-mail: {email}\n\n"
        "O agendamento continua na agenda; nada foi cancelado automaticamente."
    ),
    "presence_confirmation_rule": (
        "PRESENCE CONFIRMATION RULE (CRITICAL): If one of your previous messages asked the customer to "
        "confirm their presence at an appointment, interpret the customer's reply:\n"
        "- The customer confirms (e.g. 'sim', 'confirmo', 'vou sim', 'ok'): call the `confirmar_presenca` "
        "tool and then thank the customer briefly. Only say the presence is confirmed if the tool result "
        "says so.\n"
        "- The customer wants to cancel (e.g. 'cancela', 'não vou poder'): find the appointment with "
        "`consultar_agenda` and cancel it with `cancelar_evento_google`, following the cancellation rules.\n"
        "- The customer wants another date or time (e.g. 'pode ser outro dia?', 'quero mudar pra sexta'): "
        "follow the normal rescheduling flow (check availability, book the new time, cancel the old one).\n"
        "Never mention prices or discounts.\n"
    ),
}
_FALLBACK_NO_DEFERRED_REPLY_RULE = (
    "NO DEFERRED REPLY RULE (CRITICAL): You only speak when the customer sends a message — you can "
    "NEVER send a second message later on your own. So NEVER promise to come back with something "
    "(e.g. 'só um instante', 'já te passo', 'vou verificar e te retorno', 'aguarde'). Deliver the "
    "complete answer in THIS message: use the information already in your context or call the "
    "available tool now and answer with its result. If the information is not available, say so "
    "clearly in this same message and offer the next step (e.g. talk to the team) instead of "
    "promising a later reply.\n"
)

# D4 (lembrete de retorno): cópia do que a migration 0021_return_reminder grava.
_FALLBACK_RETURN_TEXTS = {
    'return_reminder_whatsapp': 'Olá, {nome}! Já está na hora de voltar {empresa_trecho}para {servico}. Quer que eu veja os horários disponíveis para você? É só responder aqui.',
    'return_reminder_email_subject': 'Hora de voltar: {servico}',
    'return_reminder_email_body': 'Olá, {nome}!\n\nJá está na hora de voltar {empresa_trecho}para {servico}.\n\nPara escolher um horário, é só falar com a gente: {link_agendar}\n',
}

# D3 (recuperação de quem não agendou): cópia do que a migration 0020_lead_recovery grava.
_FALLBACK_RECOVERY_TEXTS = {
    'recovery_first_fallback': 'Oi, {nome}! Vi que você conversou com a gente e não chegou a marcar um horário. Quer que eu veja as opções para você? É só responder aqui.',
    'recovery_second_attempt': 'Oi, {nome}! Ainda posso te ajudar a marcar um horário? É só responder esta mensagem.',
}

# D2 (fila de espera e encaixe): cópia do que a migration 0019_waitlist grava.
_FALLBACK_WAITLIST_TEXTS = {
    'waitlist_offer_whatsapp': 'Olá, {nome}! Abriu uma vaga para {servico} {empresa_trecho}em {data} às {hora}. Quer ficar com ela? Responda SIM nos próximos {minutos} minutos. A vaga fica com quem confirmar primeiro.',
    'waitlist_offer_earlier_whatsapp': 'Olá, {nome}! Abriu uma vaga antes do seu horário: {servico} {empresa_trecho}em {data} às {hora}. Quer adiantar? Responda SIM nos próximos {minutos} minutos e trocamos o seu horário. A vaga fica com quem confirmar primeiro.',
    'waitlist_filled_email_subject': 'A vaga de {data} às {hora} já foi preenchida',
    'waitlist_no_show_released_email_subject': 'Seu horário de {data} às {hora} foi liberado',
    'waitlist_offer_email_subject': 'Abriu uma vaga: {servico} em {data} às {hora}',
    'waitlist_offer_email_body': 'Olá, {nome}!\n\nAbriu uma vaga para {servico} {empresa_trecho}em {data} às {hora}.\n\nPara ficar com ela, acesse o link e confirme nos próximos {minutos} minutos:\n{link_aceitar}\n\nA vaga fica com quem confirmar primeiro.',
    'waitlist_filled': 'Oi, {nome}! A vaga de {data} às {hora} já foi preenchida. Assim que abrir outra, a gente te avisa.',
    'waitlist_no_show_released': 'Olá, {nome}. Como não recebemos a confirmação, liberamos o seu horário de {servico} em {data} às {hora}. Se quiser marcar de novo, é só responder esta mensagem.',
    'waitlist_filled_reception_subject': 'Encaixe feito: {nome} em {data} às {hora}',
    'waitlist_filled_reception_body': 'A vaga de {servico} em {data} às {hora} foi preenchida automaticamente.\n\nCliente: {nome}\nTelefone: {telefone}\nE-mail: {email}\nOrigem: {origem}\n',
    'waitlist_unfilled_reception_subject': 'Vaga não preenchida: {data} às {hora}',
    'waitlist_unfilled_reception_body': 'A vaga de {servico} em {data} às {hora} continua livre.\nMotivo: {motivo}\n',
    'waitlist_rule': "WAITLIST RULE (CRITICAL):\n- When `consultar_agenda` shows no free time on the day or period the customer wants, offer to put the customer on the waiting list. If they accept, call `entrar_fila_espera` with the service and the desired date range (and period: manha, tarde or noite, if they said one).\n- If the customer asks to leave the waiting list, call `sair_fila_espera`.\n- After booking an appointment that is more than 2 days away, ask if the customer wants to be told if an earlier time opens up. If they say yes, call `avisar_se_abrir_antes`.\n- If one of your previous messages offered an open slot and the customer accepts (e.g. 'sim', 'quero'), call `aceitar_vaga`. Only say the slot is theirs if the tool result says so; if the tool says the slot was already taken, tell them kindly.\nNever mention prices or discounts.\n",
}

# Casa apenas placeholders simples do tipo {nome_da_chave} — mesma técnica de
# `prompts/load_prompt.py`: um placeholder desconhecido (ex.: um exemplo JSON
# colado pelo admin) fica intacto no texto em vez de estourar KeyError.
_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def _render(template: str, **valores) -> str:
    def _substituir(match):
        chave = match.group(1)
        if chave in valores:
            return str(valores[chave])
        return match.group(0)

    return _PLACEHOLDER_RE.sub(_substituir, template)


def _buscar_current_version(prompt_key: str) -> str:
    """Busca `current_version` no banco. Levanta exceção (sobe para o
    chamador) se o banco estiver indisponível ou o `prompt_key` não existir
    ainda — quem decide o fallback é sempre a função pública abaixo, nunca
    esta."""
    repository = SystemPromptsRepository(get_db_connection)
    prompt = repository.get_by_key(prompt_key)
    if prompt is None:
        raise ValueError(f"system_prompts sem linha para prompt_key={prompt_key!r}")
    return prompt["current_version"]


def _carregar_com_fallback(prompt_key: str, fallback: str) -> str:
    try:
        return _buscar_current_version(prompt_key)
    except Exception as e:
        print(f"[WARN] Falha ao carregar system prompt {prompt_key!r} do banco: {e}. Usando fallback local.")
        get_obs_logger(tenant_id="system", tenant_name="system", agent="system_prompt_loader").error(
            message=f"Failed to load system prompt {prompt_key!r} from DB, using local fallback: {e}",
            method="prompts.system_prompt_loader._carregar_com_fallback",
            line=0,
            thread_id="unknown",
            extra={"error": str(e), "prompt_key": prompt_key},
        )
        return fallback


def carregar_groundedness_rule() -> str:
    return _carregar_com_fallback("groundedness_rule", _FALLBACK_GROUNDEDNESS_RULE)


def carregar_chitchat_no_knowledge_rule() -> str:
    return _carregar_com_fallback("chitchat_no_knowledge_rule", _FALLBACK_CHITCHAT_NO_KNOWLEDGE_RULE)


def carregar_booking_integrity_rule() -> str:
    return _carregar_com_fallback("booking_integrity_rule", _FALLBACK_BOOKING_INTEGRITY_RULE)


def carregar_booking_invite_rule() -> str:
    """Regra do convite de agenda por e-mail ao cliente final (spec 020,
    migration 0017_booking_invite_rule)."""
    return _carregar_com_fallback("booking_invite_rule", _FALLBACK_BOOKING_INVITE_RULE)


def carregar_no_deferred_reply_rule() -> str:
    """Não prometer resposta para depois: o atendimento é pergunta → resposta
    (migration 0020_no_deferred_reply)."""
    return _carregar_com_fallback("no_deferred_reply_rule", _FALLBACK_NO_DEFERRED_REPLY_RULE)


def carregar_routing_agent_prompt(previous_turn_intent: str) -> str:
    """Carrega o template do routing_agent (do banco, com fallback local) e
    renderiza o placeholder `{previous_turn_intent}`."""
    template = _carregar_com_fallback("routing_agent", _FALLBACK_ROUTING_AGENT_TEMPLATE)
    return _render(template, previous_turn_intent=previous_turn_intent)


def carregar_past_date_awareness_rule(data_hoje_iso: str) -> str:
    """Carrega a regra global de data já passada (do banco, com fallback local)
    e renderiza o placeholder `{data_hoje_iso}`. Usada pelo institutional_node
    (que não tem tools de calendário, mas ainda assim precisa recusar cotações
    para datas que já passaram — ver EDI-72 e bug real descrito em
    migrations/versions/0012_past_date_awareness_rule.py)."""
    template = _carregar_com_fallback("past_date_awareness_rule", _FALLBACK_PAST_DATE_AWARENESS_RULE)
    return _render(template, data_hoje_iso=data_hoje_iso)


# EDI-141 (confirmação de agendamento): respostas aos botões e vaga liberada — cópia do
# que a migration 0023_appt_confirmation grava em `system_prompts`.
_FALLBACK_APPT_CONFIRMATION_TEXTS = {
    "presence_instructions_block": "\n\nOrientações para o seu atendimento: {instrucoes}",
    "presence_button_confirmed": "Presença confirmada, {nome}! Te esperamos em {data} às {hora}.",
    "presence_cancel_question": "Quer mesmo cancelar {servico} em {data} às {hora}?",
    "presence_cancel_yes_button": "Sim, cancelar",
    "presence_cancel_no_button": "Não, manter",
    "presence_button_cancelled": "Pronto, {nome}: seu horário de {data} às {hora} foi cancelado. Quando quiser marcar outro, é só chamar aqui.",
    "presence_button_kept": "Combinado, {nome}! Seu horário de {data} às {hora} está mantido e confirmado.",
    "presence_cancel_failed": "Não consegui cancelar agora, {nome}. Tente de novo em instantes ou fale com a gente por aqui.",
    "presence_button_already": "Este agendamento já foi atualizado. Se precisar de algo, é só me dizer.",
    "presence_slot_released": "Olá, {nome}. Como não recebemos sua confirmação, liberamos o horário de {servico} em {data} às {hora}. Se ainda quiser ser atendido, responda aqui que encontramos outro horário.",
    "presence_slot_released_email_subject": "Seu horário de {data} às {hora} foi liberado",
    "presence_no_show_released_subject": "Vaga liberada por falta de confirmação: {nome} em {data} às {hora}",
    "presence_no_show_released_body": "O cliente abaixo não respondeu ao pedido de confirmação e o horário foi liberado na agenda.\n\nNome: {nome}\nServiço: {servico}\nHorário: {data} às {hora}\nTelefone: {telefone}\nE-mail: {email}\n\nSe a lista de espera estiver ligada, a vaga já foi oferecida ao próximo da fila.",
}

# Horário que já passou — cópia do que a migration 0024_past_booking_reply grava.
_FALLBACK_PAST_BOOKING_TEXTS = {
    "presence_button_past": (
        "Oi, {nome}! Seu horário de {data_hora} já passou, então não dá mais para alterar por aqui. "
        "Quer marcar um novo horário?"
    ),
    "past_booking_rule": (
        "PAST APPOINTMENT RULE (CRITICAL): When the conversation shows that the customer's appointment "
        "time has already passed, you do NOT know whether they attended. NEVER state or imply that they "
        "attended, that they missed it, or that they did not miss anything. If they ask about it (e.g. "
        "'perdi?', 'ainda dá tempo?'), say only that the appointment was at that date and time and has "
        "already passed, ask whether they managed to attend, and offer to book a new time if they did not.\n"
    ),
}

# Vaga liberada por falta de confirmação — cópia do que a migration 0025_release_notice grava.
_FALLBACK_RELEASE_NOTICE_TEXTS = {
    "presence_button_released": (
        "Oi, {nome}! Seu horário de {data_hora} foi cancelado porque não recebemos sua confirmação a tempo. "
        "Quer marcar um novo horário?"
    ),
    "presence_customer_not_notified": (
        "\n\nATENÇÃO: não conseguimos avisar o cliente sobre o cancelamento, nem pelo WhatsApp nem por e-mail. "
        "Entre em contato com ele."
    ),
    "released_booking_context": (
        "RELEASED APPOINTMENT (CRITICAL): This customer had an appointment on {data_hora} that was CANCELLED "
        "automatically because they did not confirm it in time. That slot is no longer theirs. If they ask about "
        "it, ask whether they can still come, or try to confirm it, say clearly and kindly that it was cancelled "
        "for lack of confirmation and offer to book a new time. NEVER say that you could not find an appointment "
        "and NEVER say that this appointment is confirmed or still valid.\n"
        "This is the appointment the customer is talking about. Do NOT bring up any older appointment found in "
        "the history or in the previous session summary, unless the customer mentions it first.\n"
        "Details already on file: full name: {nome_completo}; phone: {telefone}; e-mail: {email}. Do NOT ask for "
        "these again; when booking, ask only for what is shown as 'não informado'.\n"
        "If they still want to come (e.g. 'sim, quero ir'), check availability right away: if that same slot is "
        "still in the future and free, offer it first; otherwise offer other times. Only say it is booked after "
        "the booking tool succeeds.\n"
    ),
}


def carregar_presence_text(prompt_key: str) -> str:
    """Textos da confirmação de presença (D1, migration 0018_presence_confirm) e da
    fila de espera (D2, migration 0019_waitlist)."""
    fallbacks = {
        **_FALLBACK_PRESENCE_TEXTS, **_FALLBACK_APPT_CONFIRMATION_TEXTS, **_FALLBACK_WAITLIST_TEXTS,
        **_FALLBACK_RECOVERY_TEXTS, **_FALLBACK_RETURN_TEXTS, **_FALLBACK_PAST_BOOKING_TEXTS,
        **_FALLBACK_RELEASE_NOTICE_TEXTS,
    }
    if prompt_key not in fallbacks:
        raise KeyError(prompt_key)
    return _carregar_com_fallback(prompt_key, fallbacks[prompt_key])


def carregar_presence_confirmation_rule() -> str:
    return carregar_presence_text("presence_confirmation_rule")


def carregar_past_booking_rule() -> str:
    """Não afirmar se a pessoa compareceu ou faltou (migration 0024_past_booking_reply)."""
    return carregar_presence_text("past_booking_rule")


def carregar_waitlist_rule() -> str:
    return carregar_presence_text("waitlist_rule")
