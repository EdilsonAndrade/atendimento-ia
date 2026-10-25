"""tenant_whatsapp_connections: WhatsApp Oficial (Meta Cloud API) por tenant (EDI-133)

Revision ID: 0014_wa_official_conn
Revises: 0013_tenant_users
Create Date: 2026-10-25

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
O EDI-133 permite que o cliente conecte o WhatsApp Oficial pela janela da Meta
(Embedded Signup). Envio e recebimento vão direto na Graph API, então cada
tenant guarda aqui a WABA, o número e o token de negócio da Meta.

- Um registro por tenant (`tenant_id` único) e `phone_number_id` único: o
  webhook da Meta descobre o tenant pelo `phone_number_id`.
- `access_token_encrypted` / `pin_encrypted`: criptografados com Fernet
  (`TOKEN_ENCRYPTION_KEY`), nunca em texto puro.
- `onboarding_type`: `coexistence` (número segue no app WhatsApp Business) ou
  `cloud_api` (número novo, registrado com PIN) — define como desconectar.

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0014_wa_official_conn"
down_revision: Union[str, None] = "0013_tenant_users"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_whatsapp_connections (
            tenant_id character varying(50) NOT NULL PRIMARY KEY
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            waba_id text NOT NULL,
            phone_number_id text NOT NULL,
            onboarding_type text NOT NULL
                CHECK (onboarding_type IN ('coexistence', 'cloud_api')),
            display_phone_number text NULL,
            verified_name text NULL,
            access_token_encrypted text NULL,
            pin_encrypted text NULL,
            status text NOT NULL CHECK (status IN ('connected', 'error')),
            error_message text NULL,
            connected_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_tenant_whatsapp_connections_phone "
        "ON public.tenant_whatsapp_connections (phone_number_id)"
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_whatsapp_connections")
