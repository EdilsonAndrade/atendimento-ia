"""Adapters Postgres dos templates e modelos sugeridos (EDI-140) — Infrastructure layer."""
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from infrastructure.connection import DB_URI
from modules.whatsapp_templates.domain.template import MessageTemplate, TemplateButton, TemplateSuggestion

_COLUMNS = (
    "tenant_id, meta_template_id, name, language, category, status, body, examples, buttons, "
    "rejected_reason, updated_at"
)


def _connect():
    return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)


def _buttons(raw) -> tuple[TemplateButton, ...]:
    return tuple(
        TemplateButton(text=item.get("text") or "", type=item.get("type") or "QUICK_REPLY") for item in raw or []
    )


def _buttons_json(buttons: tuple[TemplateButton, ...]) -> Jsonb:
    return Jsonb([{"type": button.type, "text": button.text} for button in buttons])


def _to_template(row: dict) -> MessageTemplate:
    return MessageTemplate(
        tenant_id=row["tenant_id"],
        meta_template_id=row["meta_template_id"],
        name=row["name"],
        language=row["language"],
        category=row["category"],
        status=row["status"],
        body=row["body"],
        examples=tuple(row["examples"] or ()),
        buttons=_buttons(row["buttons"]),
        rejected_reason=row["rejected_reason"],
        updated_at=row["updated_at"],
    )


_UPSERT = f"""
    INSERT INTO whatsapp_message_templates
        (tenant_id, meta_template_id, name, language, category, status, body, examples, buttons, rejected_reason)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (tenant_id, name, language) DO UPDATE SET
        meta_template_id = COALESCE(EXCLUDED.meta_template_id, whatsapp_message_templates.meta_template_id),
        category = EXCLUDED.category,
        status = EXCLUDED.status,
        body = EXCLUDED.body,
        examples = EXCLUDED.examples,
        buttons = EXCLUDED.buttons,
        rejected_reason = EXCLUDED.rejected_reason,
        updated_at = CASE
            WHEN whatsapp_message_templates.status IS DISTINCT FROM EXCLUDED.status
              OR whatsapp_message_templates.body IS DISTINCT FROM EXCLUDED.body
            THEN now() ELSE whatsapp_message_templates.updated_at END
"""


def _upsert_params(template: MessageTemplate) -> tuple:
    return (
        template.tenant_id,
        template.meta_template_id,
        template.name,
        template.language,
        template.category,
        template.status,
        template.body,
        list(template.examples),
        _buttons_json(template.buttons),
        template.rejected_reason,
    )


class PostgresTemplateRepository:
    def list_by_tenant(self, tenant_id: str) -> list[MessageTemplate]:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"SELECT {_COLUMNS} FROM whatsapp_message_templates WHERE tenant_id = %s ORDER BY name, language",
                (tenant_id,),
            )
            return [_to_template(row) for row in cur.fetchall()]

    def get(self, tenant_id: str, name: str, language: str) -> MessageTemplate | None:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"SELECT {_COLUMNS} FROM whatsapp_message_templates "
                "WHERE tenant_id = %s AND name = %s AND language = %s",
                (tenant_id, name, language),
            )
            row = cur.fetchone()
            return _to_template(row) if row else None

    def upsert(self, template: MessageTemplate) -> None:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(_UPSERT, _upsert_params(template))

    def replace_all(self, tenant_id: str, templates: list[MessageTemplate]) -> None:
        with psycopg.connect(DB_URI, prepare_threshold=0) as conn:  # transação única
            with conn.cursor() as cur:
                for template in templates:
                    cur.execute(_UPSERT, _upsert_params(template))
                keys = [f"{template.name}\x1f{template.language}" for template in templates]
                cur.execute(
                    "DELETE FROM whatsapp_message_templates "
                    "WHERE tenant_id = %s AND NOT (name || chr(31) || language = ANY(%s))",
                    (tenant_id, keys),
                )

    def delete_by_name(self, tenant_id: str, name: str) -> None:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM whatsapp_message_templates WHERE tenant_id = %s AND name = %s", (tenant_id, name))

    def update_status_by_meta_id(self, meta_template_id: str, status: str, reason: str | None) -> bool:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE whatsapp_message_templates SET status = %s, rejected_reason = %s, updated_at = now() "
                "WHERE meta_template_id = %s",
                (status, reason, meta_template_id),
            )
            return cur.rowcount > 0


class PostgresTemplateSuggestionRepository:
    def list_active(self) -> list[TemplateSuggestion]:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT key, title, name, language, category, body, examples, buttons "
                "FROM whatsapp_template_suggestions WHERE active ORDER BY sort_order, key"
            )
            return [
                TemplateSuggestion(
                    key=row["key"],
                    title=row["title"],
                    name=row["name"],
                    language=row["language"],
                    category=row["category"],
                    body=row["body"],
                    examples=tuple(row["examples"] or ()),
                    buttons=_buttons(row["buttons"]),
                )
                for row in cur.fetchall()
            ]
