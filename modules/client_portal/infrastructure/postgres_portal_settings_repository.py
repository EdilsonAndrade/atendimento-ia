"""Configurações do portal do cliente por tenant (`tenants.portal_whatsapp_qr_enabled`)."""
import psycopg

from infrastructure.connection import DB_URI


class PostgresPortalSettingsRepository:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0)

    def get_whatsapp_qr_enabled(self, tenant_id: str) -> bool | None:
        """None quando o tenant não existe."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT portal_whatsapp_qr_enabled FROM tenants WHERE id = %s", (tenant_id,))
                row = cur.fetchone()
        return row[0] if row else None

    def set_whatsapp_qr_enabled(self, tenant_id: str, enabled: bool) -> bool | None:
        """Devolve o valor salvo, ou None quando o tenant não existe."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE tenants SET portal_whatsapp_qr_enabled = %s WHERE id = %s "
                    "RETURNING portal_whatsapp_qr_enabled",
                    (enabled, tenant_id),
                )
                row = cur.fetchone()
        return row[0] if row else None
