"""EDI-139 — assinatura dos planos (Asaas): domínio, casos de uso e webhook."""
from datetime import datetime, timedelta, timezone

import pytest

from modules.billing.application.asaas_webhook import HandleAsaasEventUseCase
from modules.billing.application.check_subscription_access import CheckSubscriptionAccessUseCase
from modules.billing.application.plans import PlanAdminUseCase
from modules.billing.application.ports import (
    CheckoutSession,
    PlanNotFoundError,
    SubscriptionStateError,
    TenantNotFoundError,
)
from modules.billing.application.subscriptions import BillingDetails, ClientSubscriptionUseCase, SubscriptionAdminUseCase
from modules.billing.domain.plan import InvalidPlanError, Plan
from modules.billing.domain.subscription import (
    STATUS_ACTIVE,
    STATUS_CANCELED,
    STATUS_PAST_DUE,
    STATUS_PENDING_PAYMENT,
    STATUS_SUSPENDED,
    STATUS_TRIALING,
    InvalidSubscriptionError,
    Subscription,
)

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
ESSENTIAL = Plan(id="plan-essential", name="Essencial", monthly_price_cents=69700, setup_fee_cents=190000,
                 monthly_conversation_limit=500)
PRO = Plan(id="plan-pro", name="Profissional", monthly_price_cents=149000, setup_fee_cents=390000,
           monthly_conversation_limit=1500)


class FakePlans:
    def __init__(self, *plans: Plan):
        self.plans = {plan.id: plan for plan in plans}

    def list(self, only_active=False):
        return [p for p in self.plans.values() if p.active or not only_active]

    def get(self, plan_id):
        return self.plans.get(plan_id)

    def create(self, plan):
        plan = plan.with_changes(id=f"plan-{len(self.plans) + 1}")
        self.plans[plan.id] = plan
        return plan

    def save(self, plan):
        self.plans[plan.id] = plan
        return plan


class FakeSubscriptions:
    def __init__(self, tenants=("clinica",)):
        self.tenants = set(tenants)
        self.items: dict[str, Subscription] = {}

    def tenant_exists(self, tenant_id):
        return tenant_id in self.tenants

    def get(self, tenant_id):
        return self.items.get(tenant_id)

    def find_by_checkout(self, checkout_id):
        return next(
            (s for s in self.items.values() if checkout_id in (s.asaas_checkout_id, s.asaas_setup_checkout_id)), None
        )

    def find_by_asaas_subscription(self, asaas_subscription_id):
        return next((s for s in self.items.values() if s.asaas_subscription_id == asaas_subscription_id), None)

    def save(self, subscription):
        self.items[subscription.tenant_id] = subscription


class FakeCounter:
    def __init__(self, total=0):
        self.total = total

    def count_since(self, tenant_id, since):
        return self.total


class FakeGateway:
    def __init__(self):
        self.calls = []

    def save_customer(self, subscription):
        self.calls.append(("customer", subscription.billing_cpf_cnpj))
        return subscription.asaas_customer_id or "cus_1"

    def create_subscription_checkout(self, subscription, customer_id, description):
        self.calls.append(("subscription_checkout", subscription.monthly_price_cents))
        return CheckoutSession(id="chk_sub", url="https://asaas.test/c/chk_sub")

    def create_setup_fee_checkout(self, subscription, customer_id, description):
        self.calls.append(("setup_checkout", subscription.setup_fee_cents))
        return CheckoutSession(id="chk_setup", url="https://asaas.test/c/chk_setup")

    def inactivate_subscription(self, asaas_subscription_id):
        self.calls.append(("inactivate", asaas_subscription_id))


class FakeEvents:
    def __init__(self):
        self.ids = set()

    def claim(self, event_id, event_type):
        if event_id in self.ids:
            return False
        self.ids.add(event_id)
        return True

    def release(self, event_id):
        self.ids.discard(event_id)


class FakeNotifier:
    def __init__(self):
        self.overdue = []

    def payment_overdue(self, subscription):
        self.overdue.append(subscription.tenant_id)


def billing(name="Clínica", cpf_cnpj="12345678901", email="a@b.com", **changes) -> BillingDetails:
    data = dict(
        name=name,
        cpf_cnpj=cpf_cnpj,
        email=email,
        phone="(11) 97745-6057",
        postal_code="01310-100",
        address="Av. Paulista",
        address_number="1000",
        province="Bela Vista",
        city="São Paulo",
    )
    data.update(changes)
    return BillingDetails(**data)


def trialing(**changes) -> Subscription:
    base = Subscription(
        tenant_id="clinica",
        plan=ESSENTIAL,
        status=STATUS_TRIALING,
        trial_started_at=NOW - timedelta(days=1),
        trial_ends_at=NOW + timedelta(days=13),
    )
    return base.with_changes(**changes)


# ------------------------------------------------------------------------ domínio


def test_plano_rejeita_preco_negativo_e_nome_vazio():
    with pytest.raises(InvalidPlanError):
        Plan(id="x", name=" ", monthly_price_cents=100)
    with pytest.raises(InvalidPlanError):
        Plan(id="x", name="Plano", monthly_price_cents=-1)


def test_teste_libera_ate_o_prazo_e_ate_o_limite_de_conversas():
    sub = trialing(trial_conversation_limit=10)
    assert sub.ai_allowed(NOW, trial_conversations_used=9)
    assert not sub.ai_allowed(NOW, trial_conversations_used=10)
    assert not sub.ai_allowed(NOW + timedelta(days=14))


def test_preco_sob_medida_sobrescreve_o_plano():
    sub = trialing(custom_monthly_price_cents=350000, custom_setup_fee_cents=0)
    assert sub.monthly_price_cents == 350000
    assert sub.setup_fee_cents == 0
    assert not sub.setup_fee_due


def test_atraso_libera_so_durante_a_tolerancia():
    sub = trialing(status=STATUS_PAST_DUE, grace_until=NOW + timedelta(days=1))
    assert sub.ai_allowed(NOW)
    assert not sub.ai_allowed(NOW + timedelta(days=2))


def test_cancelada_pelo_cliente_segue_ate_o_fim_do_periodo():
    sub = trialing(status=STATUS_ACTIVE, cancel_at_period_end=True, current_period_end=NOW + timedelta(days=5))
    assert sub.ai_allowed(NOW)
    assert not sub.ai_allowed(NOW + timedelta(days=6))


def test_suspensa_e_cancelada_nunca_liberam():
    assert not trialing(status=STATUS_SUSPENDED).ai_allowed(NOW)
    assert not trialing(status=STATUS_CANCELED).ai_allowed(NOW)


# ------------------------------------------------------------------------ admin


def make_admin(subs=None, plans=None, counter=None):
    return SubscriptionAdminUseCase(subs or FakeSubscriptions(), plans or FakePlans(ESSENTIAL, PRO),
                                    counter or FakeCounter(), clock=lambda: NOW)


def test_admin_cria_assinatura_em_teste():
    subs = FakeSubscriptions()
    view = make_admin(subs).configure("clinica", "plan-essential", trial_days=14, trial_conversation_limit=50,
                                      custom_monthly_price_cents=None, custom_setup_fee_cents=None,
                                      setup_fee_waived=True)
    sub = subs.get("clinica")
    assert sub.status == STATUS_TRIALING
    assert sub.trial_ends_at == NOW + timedelta(days=14)
    assert view.ai_enabled
    assert view.trial_days_left == 14


def test_admin_sem_teste_deixa_aguardando_pagamento():
    subs = FakeSubscriptions()
    make_admin(subs).configure("clinica", "plan-essential", trial_days=0, trial_conversation_limit=None,
                               custom_monthly_price_cents=None, custom_setup_fee_cents=None, setup_fee_waived=False)
    assert subs.get("clinica").status == STATUS_PENDING_PAYMENT
    assert not subs.get("clinica").ai_allowed(NOW)


def test_admin_valida_tenant_e_plano():
    admin = make_admin()
    with pytest.raises(TenantNotFoundError):
        admin.configure("sumiu", "plan-essential", 14, None, None, None, False)
    with pytest.raises(PlanNotFoundError):
        admin.configure("clinica", "nao-existe", 14, None, None, None, False)


def test_admin_suspende_e_reativa_voltando_ao_teste():
    subs = FakeSubscriptions()
    subs.save(trialing())
    admin = make_admin(subs)
    assert admin.suspend("clinica").subscription.status == STATUS_SUSPENDED
    assert admin.reactivate("clinica").subscription.status == STATUS_TRIALING


def test_admin_edita_plano():
    plans = FakePlans(ESSENTIAL)
    updated = PlanAdminUseCase(plans).update("plan-essential", {"monthly_price_cents": 79700, "id": "hack"})
    assert updated.monthly_price_cents == 79700
    assert updated.id == "plan-essential"


# ------------------------------------------------------------------------ cliente


def make_client(subs, gateway=None):
    return ClientSubscriptionUseCase(subs, FakePlans(ESSENTIAL, PRO), FakeCounter(), gateway or FakeGateway(),
                                     clock=lambda: NOW)


def test_cliente_assina_e_recebe_link_do_checkout():
    subs = FakeSubscriptions()
    subs.save(trialing())
    gateway = FakeGateway()
    url = make_client(subs, gateway).start_checkout("clinica", "plan-pro", billing("Clínica Demo", "12.345.678/0001-90", "financeiro@clinica.com"))
    sub = subs.get("clinica")
    assert url == "https://asaas.test/c/chk_sub"
    assert sub.plan.id == "plan-pro"
    assert sub.billing_cpf_cnpj == "12345678000190"
    assert sub.asaas_checkout_id == "chk_sub"
    assert sub.status == STATUS_TRIALING  # teste segue valendo até pagar
    assert ("subscription_checkout", 149000) in gateway.calls


def test_cliente_com_teste_vencido_fica_aguardando_pagamento():
    subs = FakeSubscriptions()
    subs.save(trialing(trial_ends_at=NOW - timedelta(days=1)))
    make_client(subs).start_checkout("clinica", "plan-essential", billing("Clínica", "12345678901", "a@b.com"))
    assert subs.get("clinica").status == STATUS_PENDING_PAYMENT


def test_cliente_nao_assina_com_documento_invalido_nem_ativo():
    subs = FakeSubscriptions()
    subs.save(trialing())
    client = make_client(subs)
    with pytest.raises(InvalidSubscriptionError):
        client.start_checkout("clinica", "plan-essential", billing("Clínica", "123", "a@b.com"))
    subs.save(trialing(status=STATUS_ACTIVE))
    with pytest.raises(SubscriptionStateError):
        client.start_checkout("clinica", "plan-essential", billing("Clínica", "12345678901", "a@b.com"))


def test_implantacao_exige_cliente_e_nao_dispensada():
    subs = FakeSubscriptions()
    subs.save(trialing())
    client = make_client(subs)
    with pytest.raises(SubscriptionStateError):
        client.start_setup_fee_checkout("clinica")
    subs.save(trialing(asaas_customer_id="cus_1"))
    assert client.start_setup_fee_checkout("clinica") == "https://asaas.test/c/chk_setup"
    subs.save(trialing(asaas_customer_id="cus_1", setup_fee_waived=True))
    with pytest.raises(SubscriptionStateError):
        client.start_setup_fee_checkout("clinica")


def test_cancelamento_inativa_no_asaas_e_mantem_ate_o_fim():
    subs = FakeSubscriptions()
    subs.save(trialing(status=STATUS_ACTIVE, asaas_subscription_id="sub_1", current_period_end=NOW + timedelta(days=9)))
    gateway = FakeGateway()
    make_client(subs, gateway).cancel("clinica")
    assert ("inactivate", "sub_1") in gateway.calls
    assert subs.get("clinica").cancel_at_period_end


# ------------------------------------------------------------------------ bloqueio


def test_checagem_ignora_tenant_sem_assinatura_e_falha_aberta():
    assert CheckSubscriptionAccessUseCase(FakeSubscriptions(), FakeCounter()).execute("clinica") is False

    class Broken(FakeSubscriptions):
        def get(self, tenant_id):
            raise RuntimeError("db fora")

    assert CheckSubscriptionAccessUseCase(Broken(), FakeCounter()).execute("clinica") is False


def test_checagem_bloqueia_teste_esgotado():
    subs = FakeSubscriptions()
    subs.save(trialing(trial_conversation_limit=5))
    assert CheckSubscriptionAccessUseCase(subs, FakeCounter(total=5), clock=lambda: NOW).execute("clinica") is True
    assert CheckSubscriptionAccessUseCase(subs, FakeCounter(total=4), clock=lambda: NOW).execute("clinica") is False


# ------------------------------------------------------------------------ webhook


def make_webhook(subs):
    events, notifier = FakeEvents(), FakeNotifier()
    return HandleAsaasEventUseCase(subs, events, notifier, clock=lambda: NOW), events, notifier


def test_checkout_pago_ativa_e_evento_repetido_e_ignorado():
    subs = FakeSubscriptions()
    subs.save(trialing(status=STATUS_PENDING_PAYMENT, asaas_checkout_id="chk_sub"))
    webhook, _, _ = make_webhook(subs)
    event = {"id": "evt_1", "event": "CHECKOUT_PAID", "checkout": {"id": "chk_sub"}}
    webhook.execute(event)
    sub = subs.get("clinica")
    assert sub.status == STATUS_ACTIVE
    assert sub.current_period_end > NOW

    subs.save(sub.with_changes(status=STATUS_SUSPENDED))
    webhook.execute(event)  # repetido: não reativa
    assert subs.get("clinica").status == STATUS_SUSPENDED


def test_checkout_da_implantacao_marca_como_paga():
    subs = FakeSubscriptions()
    subs.save(trialing(status=STATUS_ACTIVE, asaas_setup_checkout_id="chk_setup"))
    webhook, _, _ = make_webhook(subs)
    webhook.execute({"id": "evt_2", "event": "CHECKOUT_PAID", "checkout": {"id": "chk_setup"}})
    assert subs.get("clinica").setup_fee_paid_at == NOW
    assert not subs.get("clinica").setup_fee_due


def test_assinatura_criada_guarda_o_id_e_pagamentos_atualizam_o_status():
    subs = FakeSubscriptions()
    subs.save(trialing(status=STATUS_PENDING_PAYMENT, asaas_checkout_id="chk_sub"))
    webhook, _, notifier = make_webhook(subs)
    webhook.execute({"id": "evt_3", "event": "SUBSCRIPTION_CREATED",
                     "subscription": {"id": "sub_1", "checkoutSession": "chk_sub"}})
    assert subs.get("clinica").asaas_subscription_id == "sub_1"

    webhook.execute({"id": "evt_4", "event": "PAYMENT_OVERDUE", "payment": {"subscription": "sub_1"}})
    assert subs.get("clinica").status == STATUS_PAST_DUE
    assert subs.get("clinica").grace_until == NOW + timedelta(days=3)
    assert notifier.overdue == ["clinica"]

    webhook.execute({"id": "evt_5", "event": "PAYMENT_CONFIRMED",
                     "payment": {"subscription": "sub_1", "dueDate": "2026-12-07"}})
    sub = subs.get("clinica")
    assert sub.status == STATUS_ACTIVE
    assert sub.grace_until is None
    assert sub.current_period_end == datetime(2027, 1, 7, tzinfo=timezone.utc)


def test_inativacao_respeita_cancelamento_do_cliente():
    subs = FakeSubscriptions()
    subs.save(trialing(status=STATUS_ACTIVE, asaas_subscription_id="sub_1", cancel_at_period_end=True))
    webhook, _, _ = make_webhook(subs)
    webhook.execute({"id": "evt_6", "event": "SUBSCRIPTION_INACTIVATED", "subscription": {"id": "sub_1"}})
    assert subs.get("clinica").status == STATUS_ACTIVE

    subs.save(subs.get("clinica").with_changes(cancel_at_period_end=False))
    webhook.execute({"id": "evt_7", "event": "SUBSCRIPTION_DELETED", "subscription": {"id": "sub_1"}})
    assert subs.get("clinica").status == STATUS_CANCELED


def test_falha_ao_aplicar_libera_o_evento_para_reenvio():
    class Broken(FakeSubscriptions):
        def find_by_checkout(self, checkout_id):
            raise RuntimeError("db fora")

    webhook, events, _ = make_webhook(Broken())
    with pytest.raises(RuntimeError):
        webhook.execute({"id": "evt_8", "event": "CHECKOUT_PAID", "checkout": {"id": "chk"}})
    assert "evt_8" not in events.ids


# ------------------------------------------------------------ gateway Asaas


def test_checkout_item_name_respects_asaas_limit():
    from modules.billing.infrastructure.asaas_gateway import ITEM_NAME_MAX_LENGTH, _item

    item = _item("Implantação Plano Com Um Nome Muito Comprido", 190000)

    assert len(item["name"]) <= ITEM_NAME_MAX_LENGTH
    assert item["value"] == 1900.0
    assert item["description"] == "InterasisAI Connect"
    assert _item("Plano Essencial", 69700)["name"] == "Plano Essencial"


def test_checkout_que_falha_guarda_o_cliente_do_asaas():
    from modules.billing.application.ports import BillingGatewayError

    class FailingCheckout(FakeGateway):
        def create_subscription_checkout(self, subscription, customer_id, description):
            raise BillingGatewayError("Checkout desabilitado.")

    subs = FakeSubscriptions()
    subs.save(trialing())
    gateway = FailingCheckout()
    use_case = make_client(subs, gateway)

    with pytest.raises(BillingGatewayError):
        use_case.start_checkout("clinica", "plan-essential", billing("Clínica", "12345678000190", "a@b.com"))

    assert subs.get("clinica").asaas_customer_id == "cus_1"


def test_checkout_exige_telefone_e_endereco():
    subs = FakeSubscriptions()
    subs.save(trialing())
    client = make_client(subs)
    with pytest.raises(InvalidSubscriptionError, match="telefone"):
        client.start_checkout("clinica", "plan-essential", billing(phone="1234"))
    with pytest.raises(InvalidSubscriptionError, match="CEP"):
        client.start_checkout("clinica", "plan-essential", billing(postal_code="0131"))
    with pytest.raises(InvalidSubscriptionError, match="número"):
        client.start_checkout("clinica", "plan-essential", billing(address_number=" "))


def test_checkout_guarda_endereco_normalizado():
    subs = FakeSubscriptions()
    subs.save(trialing())
    make_client(subs).start_checkout("clinica", "plan-essential", billing(complement=""))
    sub = subs.get("clinica")
    assert sub.billing_phone == "11977456057"
    assert sub.billing_postal_code == "01310100"
    assert sub.billing_city == "São Paulo"
    assert sub.billing_complement is None

