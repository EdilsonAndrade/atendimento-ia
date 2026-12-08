"""Planos e assinatura do InterasisAI Connect (EDI-139).

- Admin (`X-Admin-Key`, chamado pelo servidor Next depois de validar a sessão admin):
  `/plans` e `/tenants/{tenant_id}/subscription`.
- Portal do cliente (`tenant_id` do token): `/client/subscription` e `/client/plans`.
"""
import logging
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.admin_api_key import verificar_admin_api_key
from app.core.client_auth import get_current_client
from app.schemas.billing import (
    AdminSubscriptionResponse,
    CheckoutRequest,
    CheckoutResponse,
    ClientPlan,
    ClientSubscriptionResponse,
    PlanCreate,
    PlanResponse,
    PlanUpdate,
    SubscriptionConfigure,
)
from modules.billing.application.plans import PlanAdminUseCase
from modules.billing.application.ports import (
    BillingGatewayError,
    PlanNotFoundError,
    SubscriptionNotFoundError,
    SubscriptionStateError,
    TenantNotFoundError,
)
from modules.billing.application.subscriptions import (
    BillingDetails,
    ClientSubscriptionUseCase,
    SubscriptionAdminUseCase,
)
from modules.billing.domain.plan import InvalidPlanError
from modules.billing.domain.subscription import InvalidSubscriptionError
from modules.billing.infrastructure.asaas_gateway import AsaasGateway
from modules.billing.infrastructure.postgres_billing_repositories import (
    PostgresConversationCounter,
    PostgresPlanRepository,
    PostgresSubscriptionRepository,
)
from modules.client_portal.application.auth import ClientPrincipal

logger = logging.getLogger(__name__)

plans_router = APIRouter(prefix="/plans", tags=["Cobrança (admin)"], dependencies=[Depends(verificar_admin_api_key)])
admin_subscription_router = APIRouter(
    prefix="/tenants/{tenant_id}/subscription",
    tags=["Cobrança (admin)"],
    dependencies=[Depends(verificar_admin_api_key)],
)
client_router = APIRouter(prefix="/client", tags=["Portal do Cliente - Assinatura"])


def get_plan_use_case() -> PlanAdminUseCase:
    return PlanAdminUseCase(PostgresPlanRepository())


def get_admin_use_case() -> SubscriptionAdminUseCase:
    return SubscriptionAdminUseCase(
        PostgresSubscriptionRepository(), PostgresPlanRepository(), PostgresConversationCounter()
    )


def get_client_use_case() -> ClientSubscriptionUseCase:
    return ClientSubscriptionUseCase(
        PostgresSubscriptionRepository(), PostgresPlanRepository(), PostgresConversationCounter(), AsaasGateway()
    )


@contextmanager
def _http_errors():
    try:
        yield
    except PlanNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plano não encontrado.")
    except TenantNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")
    except SubscriptionNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assinatura não configurada.")
    except SubscriptionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except (InvalidPlanError, InvalidSubscriptionError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except BillingGatewayError as exc:
        logger.error("[EDI-139] Falha no Asaas: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="O serviço de pagamento não respondeu. Tente novamente em instantes.",
        )


# ---------------------------------------------------------------- admin: planos


@plans_router.get("", response_model=list[PlanResponse])
def list_plans(use_case: PlanAdminUseCase = Depends(get_plan_use_case)):
    return [PlanResponse.from_plan(plan) for plan in use_case.list()]


@plans_router.post("", response_model=PlanResponse, status_code=status.HTTP_201_CREATED)
def create_plan(payload: PlanCreate, use_case: PlanAdminUseCase = Depends(get_plan_use_case)):
    with _http_errors():
        return PlanResponse.from_plan(use_case.create(**payload.model_dump()))


@plans_router.patch("/{plan_id}", response_model=PlanResponse)
def update_plan(plan_id: str, payload: PlanUpdate, use_case: PlanAdminUseCase = Depends(get_plan_use_case)):
    with _http_errors():
        return PlanResponse.from_plan(use_case.update(plan_id, payload.model_dump(exclude_unset=True)))


# ---------------------------------------------------------- admin: assinatura do tenant


@admin_subscription_router.get("", response_model=AdminSubscriptionResponse)
def get_subscription(tenant_id: str, use_case: SubscriptionAdminUseCase = Depends(get_admin_use_case)):
    with _http_errors():
        return AdminSubscriptionResponse.from_view(use_case.get(tenant_id))


@admin_subscription_router.put("", response_model=AdminSubscriptionResponse)
def configure_subscription(
    tenant_id: str, payload: SubscriptionConfigure, use_case: SubscriptionAdminUseCase = Depends(get_admin_use_case)
):
    with _http_errors():
        return AdminSubscriptionResponse.from_view(use_case.configure(tenant_id, **payload.model_dump()))


@admin_subscription_router.post("/suspend", response_model=AdminSubscriptionResponse)
def suspend_subscription(tenant_id: str, use_case: SubscriptionAdminUseCase = Depends(get_admin_use_case)):
    with _http_errors():
        return AdminSubscriptionResponse.from_view(use_case.suspend(tenant_id))


@admin_subscription_router.post("/reactivate", response_model=AdminSubscriptionResponse)
def reactivate_subscription(tenant_id: str, use_case: SubscriptionAdminUseCase = Depends(get_admin_use_case)):
    with _http_errors():
        return AdminSubscriptionResponse.from_view(use_case.reactivate(tenant_id))


# ------------------------------------------------------------------- portal do cliente


@client_router.get("/subscription", response_model=ClientSubscriptionResponse)
def get_client_subscription(
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: ClientSubscriptionUseCase = Depends(get_client_use_case),
):
    with _http_errors():
        return ClientSubscriptionResponse.from_view(use_case.get(principal.tenant_id))


@client_router.get("/plans", response_model=list[ClientPlan])
def list_client_plans(
    _principal: ClientPrincipal = Depends(get_current_client),
    use_case: ClientSubscriptionUseCase = Depends(get_client_use_case),
):
    return [
        ClientPlan(
            id=plan.id,
            name=plan.name,
            monthly_price_cents=plan.monthly_price_cents,
            setup_fee_cents=plan.setup_fee_cents,
            monthly_conversation_limit=plan.monthly_conversation_limit,
        )
        for plan in use_case.plans()
    ]


@client_router.post("/subscription/checkout", response_model=CheckoutResponse)
def start_checkout(
    payload: CheckoutRequest,
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: ClientSubscriptionUseCase = Depends(get_client_use_case),
):
    with _http_errors():
        billing = BillingDetails(
            name=payload.billing_name,
            cpf_cnpj=payload.billing_cpf_cnpj,
            email=payload.billing_email,
            phone=payload.billing_phone,
            postal_code=payload.billing_postal_code,
            address=payload.billing_address,
            address_number=payload.billing_address_number,
            complement=payload.billing_complement,
            province=payload.billing_province,
            city=payload.billing_city,
        )
        url = use_case.start_checkout(principal.tenant_id, payload.plan_id, billing)
    return CheckoutResponse(checkout_url=url)


@client_router.post("/subscription/setup-fee/checkout", response_model=CheckoutResponse)
def start_setup_fee_checkout(
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: ClientSubscriptionUseCase = Depends(get_client_use_case),
):
    with _http_errors():
        return CheckoutResponse(checkout_url=use_case.start_setup_fee_checkout(principal.tenant_id))


@client_router.post("/subscription/cancel", status_code=status.HTTP_204_NO_CONTENT)
def cancel_subscription(
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: ClientSubscriptionUseCase = Depends(get_client_use_case),
):
    with _http_errors():
        use_case.cancel(principal.tenant_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
