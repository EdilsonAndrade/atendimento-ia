"""waitlist: fila de espera, ofertas de vaga e encaixe automático (D2)

Revision ID: 0019_waitlist
Revises: 0018_presence_confirm
Create Date: 2026-11-16

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
D2: quando abre uma vaga (cancelamento/remarcação de um agendamento da tabela da D1),
o Connect oferece o horário sozinho — primeiro à fila de espera, depois a quem pediu
para adiantar — e o primeiro que aceitar leva.

- `waitlist_entries`: cliente na fila (serviço, janela de datas, período, validade).
- `booking_records.wants_earlier`: o cliente quer ser avisado se abrir vaga antes.
- `slot_offers`: uma vaga aberta (UNIQUE source_booking_id = uma oferta por vaga).
  `status` aberta → preenchida/encerrada por UPDATE condicional: dois "sim" ao mesmo
  tempo nunca viram dois encaixes.
- `slot_offer_candidates`: quem recebeu a oferta em cada rodada (UNIQUE por oferta +
  cliente, para ninguém receber a mesma vaga duas vezes).
- `tenant_waitlist_settings`: liga/desliga e parâmetros por tenant (padrão desligado).
- Textos e regra do agente em `system_prompts`, com fallback local em
  `prompts/system_prompt_loader.py`.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0019_waitlist"
down_revision: Union[str, None] = "0018_presence_confirm"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


WAITLIST_TEXTS = {
    "waitlist_offer_whatsapp": (
        "WAITLIST_OFFER_WHATSAPP (oferta de vaga pelo WhatsApp)",
        "Olá, {nome}! Abriu uma vaga para {servico} {empresa_trecho}em {data} às {hora}. "
        "Quer ficar com ela? Responda SIM nos próximos {minutos} minutos. "
        "A vaga fica com quem confirmar primeiro.",
    ),
    "waitlist_offer_earlier_whatsapp": (
        "WAITLIST_OFFER_EARLIER_WHATSAPP (oferta para adiantar um horário já marcado)",
        "Olá, {nome}! Abriu uma vaga antes do seu horário: {servico} {empresa_trecho}em {data} às {hora}. "
        "Quer adiantar? Responda SIM nos próximos {minutos} minutos e trocamos o seu horário. "
        "A vaga fica com quem confirmar primeiro.",
    ),
    "waitlist_offer_email_subject": (
        "WAITLIST_OFFER_EMAIL_SUBJECT (assunto do e-mail de oferta de vaga)",
        "Abriu uma vaga: {servico} em {data} às {hora}",
    ),
    "waitlist_offer_email_body": (
        "WAITLIST_OFFER_EMAIL_BODY (corpo do e-mail de oferta de vaga, com o link)",
        "Olá, {nome}!\n\n"
        "Abriu uma vaga para {servico} {empresa_trecho}em {data} às {hora}.\n\n"
        "Para ficar com ela, acesse o link e confirme nos próximos {minutos} minutos:\n{link_aceitar}\n\n"
        "A vaga fica com quem confirmar primeiro.",
    ),
    "waitlist_filled": (
        "WAITLIST_FILLED (aviso a quem não levou a vaga)",
        "Oi, {nome}! A vaga de {data} às {hora} já foi preenchida. "
        "Assim que abrir outra, a gente te avisa.",
    ),
    "waitlist_filled_email_subject": (
        "WAITLIST_FILLED_EMAIL_SUBJECT (assunto do e-mail a quem não levou a vaga)",
        "A vaga de {data} às {hora} já foi preenchida",
    ),
    "waitlist_no_show_released_email_subject": (
        "WAITLIST_NO_SHOW_RELEASED_EMAIL_SUBJECT (assunto do e-mail de horário liberado por falta de confirmação)",
        "Seu horário de {data} às {hora} foi liberado",
    ),
    "waitlist_no_show_released": (
        "WAITLIST_NO_SHOW_RELEASED (aviso ao cliente cujo horário foi liberado por falta de confirmação)",
        "Olá, {nome}. Como não recebemos a confirmação, liberamos o seu horário de {servico} "
        "em {data} às {hora}. Se quiser marcar de novo, é só responder esta mensagem.",
    ),
    "waitlist_filled_reception_subject": (
        "WAITLIST_FILLED_RECEPTION_SUBJECT (aviso à recepção de encaixe feito)",
        "Encaixe feito: {nome} em {data} às {hora}",
    ),
    "waitlist_filled_reception_body": (
        "WAITLIST_FILLED_RECEPTION_BODY (aviso à recepção de encaixe feito)",
        "A vaga de {servico} em {data} às {hora} foi preenchida automaticamente.\n\n"
        "Cliente: {nome}\nTelefone: {telefone}\nE-mail: {email}\nOrigem: {origem}\n",
    ),
    "waitlist_unfilled_reception_subject": (
        "WAITLIST_UNFILLED_RECEPTION_SUBJECT (aviso à recepção de vaga não preenchida)",
        "Vaga não preenchida: {data} às {hora}",
    ),
    "waitlist_unfilled_reception_body": (
        "WAITLIST_UNFILLED_RECEPTION_BODY (aviso à recepção de vaga não preenchida)",
        "A vaga de {servico} em {data} às {hora} continua livre.\nMotivo: {motivo}\n",
    ),
    "waitlist_rule": (
        "WAITLIST_RULE (fila de espera e encaixe, operational_node)",
        "WAITLIST RULE (CRITICAL):\n"
        "- When `consultar_agenda` shows no free time on the day or period the customer wants, offer to put "
        "the customer on the waiting list. If they accept, call `entrar_fila_espera` with the service and the "
        "desired date range (and period: manha, tarde or noite, if they said one).\n"
        "- If the customer asks to leave the waiting list, call `sair_fila_espera`.\n"
        "- After booking an appointment that is more than 2 days away, ask if the customer wants to be told if "
        "an earlier time opens up. If they say yes, call `avisar_se_abrir_antes`.\n"
        "- If one of your previous messages offered an open slot and the customer accepts (e.g. 'sim', 'quero'), "
        "call `aceitar_vaga`. Only say the slot is theirs if the tool result says so; if the tool says the slot "
        "was already taken, tell them kindly.\n"
        "Never mention prices or discounts.\n",
    ),
}


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.waitlist_entries (
            id SERIAL PRIMARY KEY,
            tenant_id character varying(50) NOT NULL
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            cliente_nome text NULL,
            cliente_telefone character varying(32) NULL,
            cliente_email text NULL,
            servico text NULL,
            window_start date NOT NULL,
            window_end date NOT NULL,
            period character varying(8) NULL CHECK (period IN ('manha', 'tarde', 'noite')),
            base_thread_id character varying(255) NULL,
            status character varying(12) NOT NULL DEFAULT 'ativo'
                CHECK (status IN ('ativo', 'encaixado', 'saiu', 'vencido')),
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        """
        CREATE INDEX IF NOT EXISTS ix_waitlist_entries_active
        ON public.waitlist_entries (tenant_id, created_at)
        WHERE status = 'ativo'
        """
    )

    conn.exec_driver_sql(
        "ALTER TABLE public.booking_records ADD COLUMN IF NOT EXISTS wants_earlier boolean NOT NULL DEFAULT false"
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.slot_offers (
            id SERIAL PRIMARY KEY,
            tenant_id character varying(50) NOT NULL
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            source_booking_id integer NOT NULL UNIQUE
                REFERENCES public.booking_records(id) ON DELETE CASCADE,
            slot_start timestamptz NOT NULL,
            slot_end timestamptz NOT NULL,
            servico text NULL,
            status character varying(12) NOT NULL DEFAULT 'aberta'
                CHECK (status IN ('aberta', 'preenchida', 'encerrada')),
            round integer NOT NULL DEFAULT 0,
            round_started_at timestamptz NULL,
            filled_by_candidate_id integer NULL,
            filled_booking_id integer NULL,
            closed_reason text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        """
        CREATE INDEX IF NOT EXISTS ix_slot_offers_open
        ON public.slot_offers (slot_start)
        WHERE status = 'aberta'
        """
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.slot_offer_candidates (
            id SERIAL PRIMARY KEY,
            offer_id integer NOT NULL REFERENCES public.slot_offers(id) ON DELETE CASCADE,
            kind character varying(10) NOT NULL CHECK (kind IN ('fila', 'adiantar')),
            waitlist_entry_id integer NULL REFERENCES public.waitlist_entries(id) ON DELETE SET NULL,
            booking_id integer NULL REFERENCES public.booking_records(id) ON DELETE SET NULL,
            client_key character varying(255) NOT NULL,
            cliente_nome text NULL,
            cliente_telefone character varying(32) NULL,
            cliente_email text NULL,
            round integer NOT NULL,
            channel character varying(16) NULL,
            link_nonce character varying(64) NULL,
            status character varying(12) NOT NULL DEFAULT 'ofertado'
                CHECK (status IN ('ofertado', 'aceitou', 'perdeu', 'expirou')),
            sent_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (offer_id, client_key)
        )
        """
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_waitlist_settings (
            tenant_id character varying(50) PRIMARY KEY
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT false,
            round_size integer NOT NULL DEFAULT 3,
            offer_minutes integer NOT NULL DEFAULT 60,
            waitlist_days integer NOT NULL DEFAULT 14,
            release_no_shows boolean NOT NULL DEFAULT false,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    for prompt_key, (titulo, conteudo) in WAITLIST_TEXTS.items():
        conn.exec_driver_sql(
            """
            INSERT INTO public.system_prompts (prompt_key, titulo, current_version, last_version)
            VALUES (%(prompt_key)s, %(titulo)s, %(conteudo)s, %(conteudo)s)
            ON CONFLICT (prompt_key) DO NOTHING
            """,
            {"prompt_key": prompt_key, "titulo": titulo, "conteudo": conteudo},
        )


def downgrade() -> None:
    conn = op.get_bind()
    keys = ", ".join(f"'{k}'" for k in WAITLIST_TEXTS)
    conn.exec_driver_sql(f"DELETE FROM public.system_prompts WHERE prompt_key IN ({keys})")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_waitlist_settings")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.slot_offer_candidates")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.slot_offers")
    conn.exec_driver_sql("ALTER TABLE public.booking_records DROP COLUMN IF EXISTS wants_earlier")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.waitlist_entries")
