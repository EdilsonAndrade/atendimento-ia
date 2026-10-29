"""tenants.portal_whatsapp_qr_enabled: liga/desliga o QR Code no portal do cliente

Revision ID: 0016_portal_qr_flag
Revises: 0015_conv_control
Create Date: 2026-10-29

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
Enquanto o app da Meta está em App Review, o portal do cliente não pode mostrar
a conexão não oficial (QR Code / Evolution) para quem não usa. O admin passa a
ligar o QR por tenant; o padrão é desligado (o portal mostra só o WhatsApp
Oficial). Instâncias já conectadas pelo admin seguem funcionando — a flag só
controla o que o cliente vê e pode fazer no portal.

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0016_portal_qr_flag"
down_revision: Union[str, None] = "0015_conv_control"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql(
        "ALTER TABLE public.tenants "
        "ADD COLUMN IF NOT EXISTS portal_whatsapp_qr_enabled boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE public.tenants DROP COLUMN IF EXISTS portal_whatsapp_qr_enabled")
