"""Planos editados no admin (EDI-139) — Application layer."""
from modules.billing.application.ports import PlanNotFoundError, PlanRepository
from modules.billing.domain.plan import Plan

EDITABLE_FIELDS = (
    "name",
    "description",
    "monthly_price_cents",
    "setup_fee_cents",
    "monthly_conversation_limit",
    "features",
    "active",
    "sort_order",
)


class PlanAdminUseCase:
    def __init__(self, repository: PlanRepository):
        self._repository = repository

    def list(self, only_active: bool = False) -> list[Plan]:
        return self._repository.list(only_active=only_active)

    def create(self, **fields) -> Plan:
        fields["features"] = tuple(fields.get("features") or ())
        return self._repository.create(Plan(id="", **fields))

    def update(self, plan_id: str, changes: dict) -> Plan:
        plan = self._repository.get(plan_id)
        if plan is None:
            raise PlanNotFoundError()
        changes = {key: value for key, value in changes.items() if key in EDITABLE_FIELDS}
        if "features" in changes:
            changes["features"] = tuple(changes["features"] or ())
        return self._repository.save(plan.with_changes(**changes))
