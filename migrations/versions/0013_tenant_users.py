"""tenant_users: login do portal do cliente (EDI-131)

Revision ID: 0013_tenant_users
Revises: 0012_past_date_awareness_rule
Create Date: 2026-10-25

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
Até aqui só o admin da InterasisAI acessava o painel. O EDI-131 cria o portal
do cliente: o admin cadastra usuários por tenant (senha temporária) e o
cliente entra com e-mail e senha para conectar o próprio WhatsApp.

- `tenant_users`: um login por pessoa, vinculado a um tenant. E-mail único
  globalmente (case-insensitive), porque o login não pede o tenant.
  `token_version` é incrementado a cada troca/reset de senha ou desativação,
  invalidando JWTs emitidos antes.
- `tenant_user_password_resets`: tokens de "esqueci a senha". Só o SHA-256 do
  token é guardado, nunca o valor enviado por e-mail.

Ambas com FK `ON DELETE CASCADE`: excluir o tenant remove seus usuários.

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0013_tenant_users"
down_revision: Union[str, None] = "0012_past_date_awareness_rule"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_users (
            id uuid DEFAULT gen_random_uuid() NOT NULL PRIMARY KEY,
            tenant_id character varying(50) NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            name text NOT NULL,
            email text NOT NULL,
            password_hash text NOT NULL,
            is_active boolean NOT NULL DEFAULT true,
            must_change_password boolean NOT NULL DEFAULT true,
            failed_attempts integer NOT NULL DEFAULT 0,
            locked_until timestamptz NULL,
            last_login_at timestamptz NULL,
            token_version integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_tenant_users_email ON public.tenant_users (lower(email))"
    )
    conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_tenant_users_tenant_id ON public.tenant_users (tenant_id)"
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_user_password_resets (
            token_hash text NOT NULL PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES public.tenant_users(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL,
            used_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_tenant_user_password_resets_user_id "
        "ON public.tenant_user_password_resets (user_id)"
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_user_password_resets")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_users")
