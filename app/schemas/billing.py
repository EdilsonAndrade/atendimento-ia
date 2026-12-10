# --- SCHEMAS (PYDANTIC) da cobrança dos planos (EDI-139) ---
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from modules.billing.application.subscriptions import SubscriptionView
from modules.billing.domain.plan import Plan

SubscriptionStatus = Literal["trialing", "pending_payment", "active", "past_due", "suspended", "canceled"]


class PlanResponse(BaseModel):
    id: str
    name: str
    description: str
    monthly_price_cents: int
    setup_fee_cents: int
    monthly_conversation_limit: Optional[int]
    features: list[str]
    active: bool
    sort_order: int

    @classmethod
    def from_plan(cls, plan: Plan) -> "PlanResponse":
        return cls(
            id=plan.id,
            name=plan.name,
            description=plan.description,
            monthly_price_cents=plan.monthly_price_cents,
            setup_fee_cents=plan.setup_fee_cents,
            monthly_conversation_limit=plan.monthly_conversation_limit,
            features=list(plan.features),
            active=plan.active,
            sort_order=plan.sort_order,
        )


class PlanCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    monthly_price_cents: int = Field(ge=0)
    setup_fee_cents: int = Field(default=0, ge=0)
    monthly_conversation_limit: Optional[int] = Field(default=None, ge=1)
    features: list[str] = Field(default_factory=list, max_length=20)
    active: bool = True
    sort_order: int = 0


class PlanUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    description: Optional[str] = Field(default=None, max_length=500)
    monthly_price_cents: Optional[int] = Field(default=None, ge=0)
    setup_fee_cents: Optional[int] = Field(default=None, ge=0)
    monthly_conversation_limit: Optional[int] = Field(default=None, ge=1)
    features: Optional[list[str]] = Field(default=None, max_length=20)
    active: Optional[bool] = None
    sort_order: Optional[int] = None


class SubscriptionConfigure(BaseModel):
    plan_id: str
    trial_days: Optional[int] = Field(default=None, ge=0, le=365)
    trial_conversation_limit: Optional[int] = Field(default=None, ge=1)
    custom_monthly_price_cents: Optional[int] = Field(default=None, ge=0)
    custom_setup_fee_cents: Optional[int] = Field(default=None, ge=0)
    setup_fee_waived: bool = False


class AdminSubscriptionResponse(BaseModel):
    tenant_id: str
    plan: PlanResponse
    status: SubscriptionStatus
    ai_enabled: bool
    trial_ends_at: Optional[datetime]
    trial_conversation_limit: Optional[int]
    trial_conversations_used: int
    conversations_this_month: int
    monthly_price_cents: int
    setup_fee_cents: int
    custom_monthly_price_cents: Optional[int]
    custom_setup_fee_cents: Optional[int]
    setup_fee_waived: bool
    setup_fee_paid: bool
    current_period_end: Optional[datetime]
    grace_until: Optional[datetime]
    cancel_at_period_end: bool
    asaas_subscription_id: Optional[str]

    @classmethod
    def from_view(cls, view: SubscriptionView) -> "AdminSubscriptionResponse":
        sub = view.subscription
        return cls(
            tenant_id=sub.tenant_id,
            plan=PlanResponse.from_plan(sub.plan),
            status=sub.status,
            ai_enabled=view.ai_enabled,
            trial_ends_at=sub.trial_ends_at,
            trial_conversation_limit=sub.trial_conversation_limit,
            trial_conversations_used=view.trial_conversations_used,
            conversations_this_month=view.conversations_this_month,
            monthly_price_cents=sub.monthly_price_cents,
            setup_fee_cents=sub.setup_fee_cents,
            custom_monthly_price_cents=sub.custom_monthly_price_cents,
            custom_setup_fee_cents=sub.custom_setup_fee_cents,
            setup_fee_waived=sub.setup_fee_waived,
            setup_fee_paid=sub.setup_fee_paid_at is not None,
            current_period_end=sub.current_period_end,
            grace_until=sub.grace_until,
            cancel_at_period_end=sub.cancel_at_period_end,
            asaas_subscription_id=sub.asaas_subscription_id,
        )


class ClientPlan(BaseModel):
    id: str
    name: str
    monthly_price_cents: int
    setup_fee_cents: int
    monthly_conversation_limit: Optional[int]


class BillingData(BaseModel):
    name: str
    cpf_cnpj: str
    email: str
    phone: Optional[str] = None
    postal_code: Optional[str] = None
    address: Optional[str] = None
    address_number: Optional[str] = None
    complement: Optional[str] = None
    province: Optional[str] = None
    city: Optional[str] = None


class ClientSubscriptionResponse(BaseModel):
    plan: ClientPlan
    status: SubscriptionStatus
    ai_enabled: bool
    trial_days_left: Optional[int]
    trial_conversations_left: Optional[int]
    conversations_this_month: int
    current_period_end: Optional[datetime]
    grace_until: Optional[datetime]
    cancel_at_period_end: bool
    setup_fee_due: bool
    billing: Optional[BillingData]

    @classmethod
    def from_view(cls, view: SubscriptionView) -> "ClientSubscriptionResponse":
        sub = view.subscription
        billing = None
        if sub.billing_name and sub.billing_cpf_cnpj and sub.billing_email:
            billing = BillingData(
                name=sub.billing_name,
                cpf_cnpj=sub.billing_cpf_cnpj,
                email=sub.billing_email,
                phone=sub.billing_phone,
                postal_code=sub.billing_postal_code,
                address=sub.billing_address,
                address_number=sub.billing_address_number,
                complement=sub.billing_complement,
                province=sub.billing_province,
                city=sub.billing_city,
            )
        return cls(
            plan=ClientPlan(
                id=sub.plan.id,
                name=sub.plan.name,
                monthly_price_cents=sub.monthly_price_cents,
                setup_fee_cents=sub.setup_fee_cents,
                monthly_conversation_limit=sub.plan.monthly_conversation_limit,
            ),
            status=sub.status,
            ai_enabled=view.ai_enabled,
            trial_days_left=view.trial_days_left,
            trial_conversations_left=view.trial_conversations_left,
            conversations_this_month=view.conversations_this_month,
            current_period_end=sub.current_period_end,
            grace_until=sub.grace_until,
            cancel_at_period_end=sub.cancel_at_period_end,
            setup_fee_due=sub.setup_fee_due,
            billing=billing,
        )


class CheckoutRequest(BaseModel):
    plan_id: str
    billing_name: str = Field(min_length=1, max_length=120)
    billing_cpf_cnpj: str = Field(min_length=11, max_length=20)
    billing_email: str = Field(min_length=3, max_length=120)
    billing_phone: str = Field(min_length=10, max_length=20)
    billing_postal_code: str = Field(min_length=8, max_length=10)
    billing_address: str = Field(min_length=1, max_length=200)
    billing_address_number: str = Field(min_length=1, max_length=20)
    billing_complement: str = Field(default="", max_length=100)
    billing_province: str = Field(min_length=1, max_length=100)
    billing_city: str = Field(min_length=1, max_length=100)


class CheckoutResponse(BaseModel):
    checkout_url: str
