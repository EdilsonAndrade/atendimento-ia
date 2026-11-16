"""results_panel: painel de resultados no portal do cliente (D5)

Revision ID: 0022_results_panel
Revises: 0021_return_reminder
Create Date: 2026-11-16

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
D5: o painel mostra ao dono o que a agenda inteligente (D1 a D4) recuperou. Os números
saem das tabelas que já existem (`booking_records`, `slot_offers`/`slot_offer_candidates`,
`follow_up_queue`, `return_reminders`); aqui só entra o ticket médio que o dono
cadastra no portal. Sem ticket médio, o painel mostra apenas quantidades (nunca R$).

- `tenant_results_settings`: `average_ticket` (NULL = não cadastrado, > 0 quando cadastrado).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0022_results_panel"
down_revision: Union[str, None] = "0021_return_reminder"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_results_settings (
            tenant_id character varying(50) PRIMARY KEY
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            average_ticket numeric(12, 2) NULL CHECK (average_ticket IS NULL OR average_ticket > 0),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP TABLE IF EXISTS public.tenant_results_settings")
