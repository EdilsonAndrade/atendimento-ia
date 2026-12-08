"""Adapters Postgres do módulo de cobrança (EDI-139) — Infrastructure layer.

Tabelas da migration `0018_billing`. A conversa contada é a sessão de atendimento
(`conversation_messages.active_thread_id`) com mensagem do cliente — vale para
WhatsApp e widget, que gravam no mesmo histórico.
"""
from datetime import datetime

import psycopg
from psycopg.rows import dict_row

from infrastructure.connection import DB_URI
from modules.billing.domain.plan import Plan
from modules.billing.domain.subscription import Subscription

_PLAN_COLUMNS = (
    "id::text AS id, name, description, monthly_price_cents, setup_fee_cents, monthly_conversation_limit, "
    "features, active, sort_order"
)

_SUBSCRIPTION_FIELDS = (
    "tenant_id",
    "status",
    "trial_started_at",
    "trial_ends_at",
    "trial_conversation_limit",
    "custom_monthly_price_cents",
    "custom_setup_fee_cents",
    "setup_fee_waived",
    "setup_fee_paid_at",
    "billing_name",
    "billing_cpf_cnpj",
    "billing_email",
    "billing_phone",
    "billing_postal_code",
    "billing_address",
    "billing_address_number",
    "billing_complement",
    "billing_province",
    "billing_city",
    "asaas_customer_id",
    "asaas_checkout_id",
    "asaas_setup_checkout_id",
    "asaas_subscription_id",
    "current_period_end",
    "grace_until",
    "cancel_at_period_end",
)


def _connect():
    return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)


def _to_plan(row: dict) -> Plan:
    return Plan(**{**row, "features": tuple(row["features"] or ())})


def _plan_from_prefixed(row: dict) -> Plan:
    return _to_plan({key[len("plan_"):]: value for key, value in row.items() if key.startswith("plan_")})


class PostgresPlanRepository:
    def list(self, only_active: bool = False) -> list[Plan]:
        where = "WHERE active" if only_active else ""
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {_PLAN_COLUMNS} FROM plans {where} ORDER BY sort_order, name")
            return [_to_plan(row) for row in cur.fetchall()]

    def get(self, plan_id: str) -> Plan | None:
        with _connect() as conn, conn.cursor() as cur:
            try:
                cur.execute(f"SELECT {_PLAN_COLUMNS} FROM plans WHERE id = %s::uuid", (plan_id,))
            except psycopg.errors.InvalidTextRepresentation:
                return None
            row = cur.fetchone()
        return _to_plan(row) if row else None

    def create(self, plan: Plan) -> Plan:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO plans (name, description, monthly_price_cents, setup_fee_cents,
                                   monthly_conversation_limit, features, active, sort_order)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING {_PLAN_COLUMNS}
                """,
                (
                    plan.name, plan.description, plan.monthly_price_cents, plan.setup_fee_cents,
                    plan.monthly_conversation_limit, list(plan.features), plan.active, plan.sort_order,
                ),
            )
            return _to_plan(cur.fetchone())

    def save(self, plan: Plan) -> Plan:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE plans SET name = %s, description = %s, monthly_price_cents = %s, setup_fee_cents = %s,
                       monthly_conversation_limit = %s, features = %s, active = %s, sort_order = %s,
                       updated_at = now()
                WHERE id = %s::uuid
                RETURNING {_PLAN_COLUMNS}
                """,
                (
                    plan.name, plan.description, plan.monthly_price_cents, plan.setup_fee_cents,
                    plan.monthly_conversation_limit, list(plan.features), plan.active, plan.sort_order, plan.id,
                ),
            )
            return _to_plan(cur.fetchone())


_SUBSCRIPTION_SELECT = (
    "SELECT "
    + ", ".join(f"s.{field}" for field in _SUBSCRIPTION_FIELDS)
    + ", p.id::text AS plan_id, p.name AS plan_name, p.description AS plan_description, "
    "p.monthly_price_cents AS plan_monthly_price_cents, p.setup_fee_cents AS plan_setup_fee_cents, "
    "p.monthly_conversation_limit AS plan_monthly_conversation_limit, p.features AS plan_features, "
    "p.active AS plan_active, p.sort_order AS plan_sort_order "
    "FROM tenant_subscriptions s JOIN plans p ON p.id = s.plan_id"
)


def _to_subscription(row: dict | None) -> Subscription | None:
    if row is None:
        return None
    return Subscription(plan=_plan_from_prefixed(row), **{field: row[field] for field in _SUBSCRIPTION_FIELDS})


class PostgresSubscriptionRepository:
    def _fetch_one(self, where: str, value: str) -> Subscription | None:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(f"{_SUBSCRIPTION_SELECT} WHERE {where} = %s", (value,))
            return _to_subscription(cur.fetchone())

    def tenant_exists(self, tenant_id: str) -> bool:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM tenants WHERE id = %s", (tenant_id,))
            return cur.fetchone() is not None

    def get(self, tenant_id: str) -> Subscription | None:
        return self._fetch_one("s.tenant_id", tenant_id)

    def find_by_checkout(self, checkout_id: str) -> Subscription | None:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"{_SUBSCRIPTION_SELECT} WHERE s.asaas_checkout_id = %s OR s.asaas_setup_checkout_id = %s",
                (checkout_id, checkout_id),
            )
            return _to_subscription(cur.fetchone())

    def find_by_asaas_subscription(self, asaas_subscription_id: str) -> Subscription | None:
        return self._fetch_one("s.asaas_subscription_id", asaas_subscription_id)

    def save(self, subscription: Subscription) -> None:
        columns = ("plan_id",) + _SUBSCRIPTION_FIELDS
        values = (subscription.plan.id,) + tuple(getattr(subscription, field) for field in _SUBSCRIPTION_FIELDS)
        updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in columns if column != "tenant_id")
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO tenant_subscriptions ({", ".join(columns)})
                VALUES ({", ".join(["%s"] * len(columns))})
                ON CONFLICT (tenant_id) DO UPDATE SET {updates}, updated_at = now()
                """,
                values,
            )


class PostgresBillingEventStore:
    def claim(self, event_id: str, event_type: str) -> bool:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO billing_events (event_id, event_type) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING 1",
                (event_id, event_type),
            )
            return cur.fetchone() is not None

    def release(self, event_id: str) -> None:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM billing_events WHERE event_id = %s", (event_id,))


class PostgresConversationCounter:
    def count_since(self, tenant_id: str, since: datetime) -> int:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT count(DISTINCT active_thread_id) AS total
                FROM conversation_messages
                WHERE tenant_id = %s AND source = 'lead' AND created_at >= %s
                """,
                (tenant_id, since),
            )
            return cur.fetchone()["total"]
