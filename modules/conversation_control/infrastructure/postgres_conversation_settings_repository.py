"""Configurações de conversa nas colunas de `tenants` (migration `0015_conv_control`)."""
import psycopg

from infrastructure.connection import DB_URI
from modules.conversation_control.domain.settings import ConversationSettings

_COLUMNS = (
    "save_external_messages",
    "auto_reply_max_count",
    "auto_reply_window_minutes",
    "auto_reply_pause_hours",
    "human_takeover_pause_minutes",
    "human_takeover_grace_minutes",
)


class PostgresConversationSettingsRepository:
    def get(self, tenant_id: str) -> ConversationSettings | None:
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {', '.join(_COLUMNS)} FROM tenants WHERE id = %s", (tenant_id,))
                row = cur.fetchone()
        if row is None:
            return None
        return ConversationSettings(**dict(zip(_COLUMNS, row)))

    def save(self, tenant_id: str, settings: ConversationSettings) -> None:
        values = settings.as_dict()
        assignments = ", ".join(f"{column} = %s" for column in _COLUMNS)
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"UPDATE tenants SET {assignments} WHERE id = %s",
                    (*(values[column] for column in _COLUMNS), tenant_id),
                )
