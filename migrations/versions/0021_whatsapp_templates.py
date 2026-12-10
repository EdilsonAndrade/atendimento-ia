"""whatsapp templates: templates do WhatsApp Oficial por tenant + modelos sugeridos (EDI-140)

Revision ID: 0021_whatsapp_templates
Revises: 0020_no_deferred_reply
Create Date: 2026-12-09

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
Fora da janela de 24h só sai mensagem por template aprovado pela Meta.

- `whatsapp_message_templates`: cópia local dos templates da WABA de cada tenant,
  com o status de aprovação (atualizado pelo webhook `message_template_status_update`
  e pela sincronização ao listar).
- `conversation_messages.source` passa a aceitar `template` (mensagem enviada por
  template fica no histórico sem contar como resposta da IA no anti-loop).
- `whatsapp_template_suggestions`: modelos sugeridos (confirmação, lembrete,
  antecipação) que o portal e o admin usam para pré-preencher o formulário. Texto
  no banco, editável sem deploy.

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0021_whatsapp_templates"
down_revision: Union[str, None] = "0020_no_deferred_reply"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.whatsapp_message_templates (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id character varying(50) NOT NULL
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            meta_template_id text NULL,
            name text NOT NULL,
            language text NOT NULL,
            category text NOT NULL,
            status text NOT NULL DEFAULT 'PENDING',
            body text NOT NULL,
            examples text[] NOT NULL DEFAULT '{}',
            buttons jsonb NOT NULL DEFAULT '[]'::jsonb,
            rejected_reason text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, name, language)
        )
        """
    )
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_whatsapp_message_templates_meta_id "
        "ON public.whatsapp_message_templates (meta_template_id) WHERE meta_template_id IS NOT NULL"
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.whatsapp_template_suggestions (
            key text PRIMARY KEY,
            title text NOT NULL,
            name text NOT NULL,
            language text NOT NULL DEFAULT 'pt_BR',
            category text NOT NULL DEFAULT 'UTILITY',
            body text NOT NULL,
            examples text[] NOT NULL DEFAULT '{}',
            buttons jsonb NOT NULL DEFAULT '[]'::jsonb,
            sort_order integer NOT NULL DEFAULT 0,
            active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        """
        INSERT INTO public.whatsapp_template_suggestions
            (key, title, name, language, category, body, examples, buttons, sort_order)
        VALUES
            ('appointment_confirmation', 'Confirmação de consulta', 'confirmacao_consulta', 'pt_BR', 'UTILITY',
             'Olá, {{1}}! Sua consulta com {{2}} está marcada para {{3}}. Podemos confirmar sua presença?',
             ARRAY['Maria', 'Dra. Ana', '12/01 às 14h'],
             '[{"type": "QUICK_REPLY", "text": "Confirmar"}, {"type": "QUICK_REPLY", "text": "Remarcar"}, {"type": "QUICK_REPLY", "text": "Cancelar"}]'::jsonb,
             1),
            ('appointment_reminder', 'Lembrete de consulta', 'lembrete_consulta', 'pt_BR', 'UTILITY',
             'Olá, {{1}}! Lembrete: sua consulta é {{2}}, em {{3}}. Qualquer imprevisto, é só responder aqui.',
             ARRAY['Maria', 'amanhã às 14h', 'Rua das Flores, 100'],
             '[{"type": "QUICK_REPLY", "text": "Confirmar"}, {"type": "QUICK_REPLY", "text": "Remarcar"}]'::jsonb,
             2),
            ('early_slot_offer', 'Oferta de antecipação', 'oferta_antecipacao', 'pt_BR', 'UTILITY',
             'Olá, {{1}}! Abriu um horário antes do seu: {{2}}. Quer antecipar sua consulta?',
             ARRAY['Maria', 'hoje às 16h'],
             '[{"type": "QUICK_REPLY", "text": "Quero antecipar"}, {"type": "QUICK_REPLY", "text": "Manter meu horário"}]'::jsonb,
             3)
        ON CONFLICT (key) DO NOTHING
        """
    )


    conn.exec_driver_sql(
        "ALTER TABLE public.conversation_messages DROP CONSTRAINT IF EXISTS ck_conversation_messages_source"
    )
    conn.exec_driver_sql(
        "ALTER TABLE public.conversation_messages ADD CONSTRAINT ck_conversation_messages_source "
        "CHECK (source IN ('lead', 'ai', 'external', 'human', 'template'))"
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("DELETE FROM public.conversation_messages WHERE source = 'template'")
    conn.exec_driver_sql(
        "ALTER TABLE public.conversation_messages DROP CONSTRAINT IF EXISTS ck_conversation_messages_source"
    )
    conn.exec_driver_sql(
        "ALTER TABLE public.conversation_messages ADD CONSTRAINT ck_conversation_messages_source "
        "CHECK (source IN ('lead', 'ai', 'external', 'human'))"
    )
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.whatsapp_template_suggestions")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.whatsapp_message_templates")
