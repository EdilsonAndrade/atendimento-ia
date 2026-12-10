"""billing: planos, assinatura por tenant e eventos do Asaas (EDI-139)

Revision ID: 0018_billing
Revises: 0017_booking_invite_rule
Create Date: 2026-12-07

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
Cobrança dos planos do InterasisAI Connect pelo Asaas, com teste grátis por
tenant (campanha das primeiras empresas).

- `plans`: planos e preços editáveis no admin (centavos). O Asaas não exige
  plano pré-cadastrado: o valor vai em cada checkout. Sem delete — `active=false`.
  Entram os 3 planos da página de vendas (valores ainda em validação).
- `tenant_subscriptions`: uma por tenant. Só tenants com registro aqui têm a IA
  condicionada à assinatura; os demais (antigos/demonstração) seguem livres.
- `billing_events`: ids (`evt_...`) dos webhooks já processados — o Asaas
  entrega "pelo menos uma vez".

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0018_billing"
down_revision: Union[str, None] = "0017_booking_invite_rule"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.plans (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name text NOT NULL,
            description text NOT NULL DEFAULT '',
            monthly_price_cents integer NOT NULL CHECK (monthly_price_cents >= 0),
            setup_fee_cents integer NOT NULL DEFAULT 0 CHECK (setup_fee_cents >= 0),
            monthly_conversation_limit integer NULL CHECK (monthly_conversation_limit > 0),
            features text[] NOT NULL DEFAULT '{}',
            active boolean NOT NULL DEFAULT true,
            sort_order integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        """
        INSERT INTO public.plans
            (name, description, monthly_price_cents, setup_fee_cents, monthly_conversation_limit, features, sort_order)
        SELECT * FROM (VALUES
            ('Essencial',
             'Para clínicas, hotéis, pousadas, escolas e buffets começarem a atender 24h.',
             69700, 190000, 500,
             ARRAY['WhatsApp Business + widget no site', 'Até 500 conversas/mês',
                   'Respostas a partir dos documentos da empresa', 'Agendamento no Google Calendar',
                   'Transbordo para atendente humano'],
             1),
            ('Profissional',
             'Para quem já tem volume e quer o agente conectado ao restante da operação.',
             149000, 390000, 1500,
             ARRAY['Tudo do Essencial', 'Até 1.500 conversas/mês', 'Integração leve com CRM',
                   'Ajustes de tom de voz e limites de resposta', 'Revisão periódica da base de documentos'],
             2),
            ('Sob medida',
             'Para operações que precisam ligar o agente aos sistemas internos da empresa.',
             290000, 800000, NULL,
             ARRAY['Tudo do Profissional', 'Volume de conversas definido em projeto',
                   'Integração com banco de dados e APIs', 'Integração com sistemas internos',
                   'Escopo, prazo e entregas fechados por escrito'],
             3)
        ) AS seed(name, description, monthly_price_cents, setup_fee_cents, monthly_conversation_limit, features, sort_order)
        WHERE NOT EXISTS (SELECT 1 FROM public.plans)
        """
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_subscriptions (
            tenant_id character varying(50) PRIMARY KEY
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            plan_id uuid NOT NULL REFERENCES public.plans(id),
            status text NOT NULL CHECK (status IN
                ('trialing', 'pending_payment', 'active', 'past_due', 'suspended', 'canceled')),
            trial_started_at timestamptz NULL,
            trial_ends_at timestamptz NULL,
            trial_conversation_limit integer NULL CHECK (trial_conversation_limit > 0),
            custom_monthly_price_cents integer NULL CHECK (custom_monthly_price_cents >= 0),
            custom_setup_fee_cents integer NULL CHECK (custom_setup_fee_cents >= 0),
            setup_fee_waived boolean NOT NULL DEFAULT false,
            setup_fee_paid_at timestamptz NULL,
            billing_name text NULL,
            billing_cpf_cnpj text NULL,
            billing_email text NULL,
            asaas_customer_id text NULL,
            asaas_checkout_id text NULL,
            asaas_setup_checkout_id text NULL,
            asaas_subscription_id text NULL UNIQUE,
            current_period_end timestamptz NULL,
            grace_until timestamptz NULL,
            cancel_at_period_end boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_tenant_subscriptions_checkout "
        "ON public.tenant_subscriptions (asaas_checkout_id)"
    )
    conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_tenant_subscriptions_setup_checkout "
        "ON public.tenant_subscriptions (asaas_setup_checkout_id)"
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.billing_events (
            event_id text PRIMARY KEY,
            event_type text NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.billing_events")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_subscriptions")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.plans")
