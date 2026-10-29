"""Adapter Postgres de `TenantUserRepository` (EDI-131) — Infrastructure layer."""
from datetime import datetime

import psycopg

from infrastructure.connection import DB_URI
from modules.client_portal.application.ports import EmailAlreadyExistsError
from modules.client_portal.domain.tenant_user import TenantUser

_COLUMNS = """
    u.id::text, u.tenant_id, u.name, u.email, u.password_hash, u.is_active,
    u.must_change_password, u.failed_attempts, u.locked_until, u.last_login_at,
    u.token_version, t.name, u.created_at, COALESCE(t.portal_whatsapp_qr_enabled, false)
"""
_SELECT = f"SELECT {_COLUMNS} FROM tenant_users u LEFT JOIN tenants t ON t.id = u.tenant_id"


def _row_to_user(row) -> TenantUser:
    return TenantUser(
        id=row[0],
        tenant_id=row[1],
        name=row[2],
        email=row[3],
        password_hash=row[4],
        is_active=row[5],
        must_change_password=row[6],
        failed_attempts=row[7],
        locked_until=row[8],
        last_login_at=row[9],
        token_version=row[10],
        tenant_name=row[11],
        created_at=row[12],
        tenant_whatsapp_qr_enabled=row[13],
    )


class PostgresTenantUserRepository:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0)

    def _fetch_one(self, query: str, params: tuple) -> TenantUser | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                row = cur.fetchone()
        return _row_to_user(row) if row else None

    def get_by_id(self, user_id: str) -> TenantUser | None:
        try:
            return self._fetch_one(f"{_SELECT} WHERE u.id = %s::uuid", (user_id,))
        except psycopg.errors.InvalidTextRepresentation:
            return None

    def get_by_email(self, email: str) -> TenantUser | None:
        return self._fetch_one(f"{_SELECT} WHERE lower(u.email) = lower(%s)", (email,))

    def list_by_tenant(self, tenant_id: str) -> list[TenantUser]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(f"{_SELECT} WHERE u.tenant_id = %s ORDER BY u.created_at", (tenant_id,))
                rows = cur.fetchall()
        return [_row_to_user(row) for row in rows]

    def tenant_exists(self, tenant_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM tenants WHERE id = %s", (tenant_id,))
                return cur.fetchone() is not None

    def create(self, tenant_id: str, name: str, email: str, password_hash: str) -> TenantUser:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO tenant_users (tenant_id, name, email, password_hash)
                        VALUES (%s, %s, %s, %s)
                        RETURNING id::text
                        """,
                        (tenant_id, name, email, password_hash),
                    )
                    user_id = cur.fetchone()[0]
        except psycopg.errors.UniqueViolation as exc:
            raise EmailAlreadyExistsError() from exc
        return self.get_by_id(user_id)

    def update_profile(
        self, tenant_id: str, user_id: str, name: str | None, is_active: bool | None
    ) -> TenantUser | None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE tenant_users
                        SET name = COALESCE(%s::text, name),
                            is_active = COALESCE(%s::boolean, is_active),
                            token_version = token_version
                                + CASE WHEN %s::boolean IS FALSE AND is_active THEN 1 ELSE 0 END,
                            updated_at = now()
                        WHERE id = %s::uuid AND tenant_id = %s
                        RETURNING id::text
                        """,
                        (name, is_active, is_active, user_id, tenant_id),
                    )
                    row = cur.fetchone()
        except psycopg.errors.InvalidTextRepresentation:
            return None
        return self.get_by_id(row[0]) if row else None

    def set_password(self, user_id: str, password_hash: str, must_change_password: bool) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE tenant_users
                    SET password_hash = %s,
                        must_change_password = %s,
                        failed_attempts = 0,
                        locked_until = NULL,
                        token_version = token_version + 1,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (password_hash, must_change_password, user_id),
                )

    def register_failed_login(self, user_id: str, failed_attempts: int, locked_until: datetime | None) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE tenant_users
                    SET failed_attempts = %s, locked_until = %s, updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (failed_attempts, locked_until, user_id),
                )

    def register_successful_login(self, user_id: str, now: datetime) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE tenant_users
                    SET failed_attempts = 0, locked_until = NULL, last_login_at = %s
                    WHERE id = %s::uuid
                    """,
                    (now, user_id),
                )

    def delete(self, tenant_id: str, user_id: str) -> bool:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM tenant_users WHERE id = %s::uuid AND tenant_id = %s RETURNING id",
                        (user_id, tenant_id),
                    )
                    return cur.fetchone() is not None
        except psycopg.errors.InvalidTextRepresentation:
            return False

    def save_reset_token(self, user_id: str, token_hash: str, expires_at: datetime) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO tenant_user_password_resets (token_hash, user_id, expires_at)
                    VALUES (%s, %s::uuid, %s)
                    """,
                    (token_hash, user_id, expires_at),
                )

    def consume_reset_token(self, token_hash: str, now: datetime) -> str | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE tenant_user_password_resets
                    SET used_at = %s
                    WHERE token_hash = %s AND used_at IS NULL AND expires_at > %s
                    RETURNING user_id::text
                    """,
                    (now, token_hash, now),
                )
                row = cur.fetchone()
        return row[0] if row else None
