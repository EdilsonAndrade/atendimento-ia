"""Plano do InterasisAI Connect (EDI-139) — Domain layer.

Valores em centavos. `monthly_conversation_limit = None` = definido em projeto
(Sob medida). Os planos vivem só no nosso banco: o Asaas recebe o valor em cada
checkout, sem plano pré-cadastrado.
"""
from dataclasses import dataclass, field, replace


class InvalidPlanError(ValueError):
    pass


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    monthly_price_cents: int
    setup_fee_cents: int = 0
    monthly_conversation_limit: int | None = None
    description: str = ""
    features: tuple[str, ...] = field(default_factory=tuple)
    active: bool = True
    sort_order: int = 0

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise InvalidPlanError("O nome do plano é obrigatório.")
        if self.monthly_price_cents < 0 or self.setup_fee_cents < 0:
            raise InvalidPlanError("Preços não podem ser negativos.")
        if self.monthly_conversation_limit is not None and self.monthly_conversation_limit < 1:
            raise InvalidPlanError("O limite de conversas precisa ser maior que zero.")

    def with_changes(self, **changes) -> "Plan":
        return replace(self, **changes)
