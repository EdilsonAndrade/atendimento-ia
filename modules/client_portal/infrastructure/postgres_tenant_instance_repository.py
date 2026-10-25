"""Adapter Postgres de `TenantInstanceRepository` (EDI-131) — Infrastructure layer.

Reaproveita a tabela `whatsapp_instances`, a mesma usada pelo webhook para
descobrir o tenant de cada mensagem recebida.
"""
import psycopg

from infrastructure.connection import DB_URI


class PostgresTenantInstanceRepository:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0)

    def get_instance_name(self, tenant_id: str) -> str | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT instance_name FROM whatsapp_instances
                    WHERE tenant_id = %s AND active = TRUE
                    ORDER BY created_at
                    LIMIT 1
                    """,
                    (tenant_id,),
                )
                row = cur.fetchone()
        return row[0] if row else None

    def instance_name_taken(self, instance_name: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM whatsapp_instances WHERE instance_name = %s", (instance_name,))
                return cur.fetchone() is not None

    def save(self, tenant_id: str, instance_name: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO whatsapp_instances (tenant_id, instance_name) VALUES (%s, %s)",
                    (tenant_id, instance_name),
                )
