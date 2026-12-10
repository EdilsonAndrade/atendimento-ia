"""billing: telefone e endereço de cobrança do tenant (EDI-139)

Revision ID: 0019_billing_address
Revises: 0018_billing
Create Date: 2026-12-08

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
O checkout do Asaas recusa clientes sem telefone e endereço completo
("O campo phone/address/postalCode... deve existir para o customer informado").
O cliente preenche esses dados na aba Assinatura do portal; ficam guardados
para reenviar ao Asaas (assinatura e implantação) sem pedir de novo.

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0019_billing_address"
down_revision: Union[str, None] = "0018_billing"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    "billing_phone",
    "billing_postal_code",
    "billing_address",
    "billing_address_number",
    "billing_complement",
    "billing_province",
    "billing_city",
)


def upgrade() -> None:
    conn = op.get_bind()
    for column in _COLUMNS:
        conn.exec_driver_sql(f"ALTER TABLE public.tenant_subscriptions ADD COLUMN IF NOT EXISTS {column} text NULL")


def downgrade() -> None:
    conn = op.get_bind()
    for column in _COLUMNS:
        conn.exec_driver_sql(f"ALTER TABLE public.tenant_subscriptions DROP COLUMN IF EXISTS {column}")
