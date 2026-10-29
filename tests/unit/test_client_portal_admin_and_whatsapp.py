"""Portal do cliente (EDI-131): gestão de usuários pelo admin e conexão WhatsApp via QR."""
from dataclasses import replace

import pytest

from modules.client_portal.application.ports import WhatsAppInstanceStatus
from modules.client_portal.application.user_admin import (
    TenantNotFoundError,
    TenantUserAdminUseCase,
    TenantUserNotFoundError,
)
from modules.client_portal.application.whatsapp_qr import WhatsAppQrUseCase, derive_instance_name
from modules.client_portal.domain.passwords import verify_password
from modules.client_portal.domain.tenant_user import TenantUser


class _FakeUserRepository:
    def __init__(self, tenants=("clinica",)):
        self.tenants = set(tenants)
        self.users = {}

    def tenant_exists(self, tenant_id):
        return tenant_id in self.tenants

    def create(self, tenant_id, name, email, password_hash):
        user = TenantUser(
            id=f"user-{len(self.users) + 1}", tenant_id=tenant_id, name=name, email=email, password_hash=password_hash
        )
        self.users[user.id] = user
        return user

    def list_by_tenant(self, tenant_id):
        return [u for u in self.users.values() if u.tenant_id == tenant_id]

    def get_by_id(self, user_id):
        return self.users.get(user_id)

    def update_profile(self, tenant_id, user_id, name, is_active):
        user = self.users.get(user_id)
        if user is None or user.tenant_id != tenant_id:
            return None
        user = replace(user, name=name or user.name, is_active=user.is_active if is_active is None else is_active)
        self.users[user_id] = user
        return user

    def set_password(self, user_id, password_hash, must_change_password):
        self.users[user_id] = replace(
            self.users[user_id], password_hash=password_hash, must_change_password=must_change_password
        )

    def delete(self, tenant_id, user_id):
        user = self.users.get(user_id)
        if user is None or user.tenant_id != tenant_id:
            return False
        del self.users[user_id]
        return True


def test_admin_cria_usuario_com_senha_temporaria():
    repo = _FakeUserRepository()
    created = TenantUserAdminUseCase(repo).create("clinica", "  Maria ", "Dono@Clinica.com")

    assert created.user.email == "dono@clinica.com"
    assert created.user.name == "Maria"
    assert verify_password(created.temporary_password, created.user.password_hash)


def test_admin_nao_cria_usuario_em_tenant_inexistente():
    with pytest.raises(TenantNotFoundError):
        TenantUserAdminUseCase(_FakeUserRepository()).create("nao-existe", "Maria", "m@x.com")


def test_admin_nao_altera_usuario_de_outro_tenant():
    repo = _FakeUserRepository(tenants=("clinica", "barbearia"))
    use_case = TenantUserAdminUseCase(repo)
    created = use_case.create("clinica", "Maria", "m@x.com")

    with pytest.raises(TenantUserNotFoundError):
        use_case.update("barbearia", created.user.id, None, False)
    with pytest.raises(TenantUserNotFoundError):
        use_case.reset_password("barbearia", created.user.id)
    with pytest.raises(TenantUserNotFoundError):
        use_case.delete("barbearia", created.user.id)


def test_reset_pelo_admin_exige_nova_troca_de_senha():
    repo = _FakeUserRepository()
    use_case = TenantUserAdminUseCase(repo)
    created = use_case.create("clinica", "Maria", "m@x.com")
    repo.users[created.user.id] = replace(created.user, must_change_password=False)

    temporary = use_case.reset_password("clinica", created.user.id)

    user = repo.users[created.user.id]
    assert user.must_change_password is True
    assert verify_password(temporary, user.password_hash)


# --- WhatsApp via QR -------------------------------------------------------------


class _FakeInstances:
    def __init__(self, by_tenant=None, taken=()):
        self.by_tenant = dict(by_tenant or {})
        self.taken = set(taken) | set(self.by_tenant.values())

    def get_instance_name(self, tenant_id):
        return self.by_tenant.get(tenant_id)

    def instance_name_taken(self, instance_name):
        return instance_name in self.taken

    def save(self, tenant_id, instance_name):
        self.by_tenant[tenant_id] = instance_name
        self.taken.add(instance_name)


class _FakeGateway:
    def __init__(self, state="close"):
        self.state = state
        self.calls = []

    def fetch_status(self, instance_name):
        self.calls.append(("status", instance_name))
        if self.state == "open":
            return WhatsAppInstanceStatus(state="open", phone_number="5511999998888", profile_name="Clínica")
        return WhatsAppInstanceStatus(state=self.state)

    def create_instance(self, instance_name):
        self.calls.append(("create", instance_name))
        return "data:image/png;base64,NOVO"

    def connect(self, instance_name):
        self.calls.append(("connect", instance_name))
        return "data:image/png;base64,ATUAL"

    def logout(self, instance_name):
        self.calls.append(("logout", instance_name))


def test_nome_da_instancia_derivado_do_tenant():
    assert derive_instance_name("Clínica Demo!") == "cl_nica_demo"
    assert derive_instance_name("barbearia_v4") == "barbearia_v4"


def test_primeira_conexao_cria_instancia_e_evita_nome_de_outro_tenant():
    instances = _FakeInstances(taken={"clinica"})
    gateway = _FakeGateway()

    result = WhatsAppQrUseCase(instances, gateway).connect("clinica")

    assert result.instance_name == "clinica_2"
    assert result.qrcode_base64 == "data:image/png;base64,NOVO"
    assert instances.by_tenant["clinica"] == "clinica_2"


def test_instancia_existente_desconectada_gera_qr_atual():
    gateway = _FakeGateway(state="close")
    result = WhatsAppQrUseCase(_FakeInstances({"clinica": "clinica"}), gateway).connect("clinica")

    assert result.state == "connecting"
    assert result.qrcode_base64 == "data:image/png;base64,ATUAL"
    assert ("create", "clinica") not in gateway.calls


def test_instancia_apagada_na_evolution_e_recriada():
    gateway = _FakeGateway(state="not_created")
    result = WhatsAppQrUseCase(_FakeInstances({"clinica": "clinica"}), gateway).connect("clinica")

    assert result.qrcode_base64 == "data:image/png;base64,NOVO"
    assert ("create", "clinica") in gateway.calls


def test_ja_conectado_nao_gera_qr():
    use_case = WhatsAppQrUseCase(_FakeInstances({"clinica": "clinica"}), _FakeGateway(state="open"))

    assert use_case.connect("clinica").qrcode_base64 is None
    qr = use_case.qrcode("clinica")
    assert qr.state == "open" and qr.qrcode_base64 is None

    instance_name, status = use_case.status("clinica")
    assert status.phone_number == "5511999998888"


def test_status_sem_instancia_e_not_created():
    instance_name, status = WhatsAppQrUseCase(_FakeInstances(), _FakeGateway()).status("clinica")
    assert instance_name is None
    assert status.state == "not_created"


def test_logout_sem_instancia_retorna_false():
    gateway = _FakeGateway()
    assert WhatsAppQrUseCase(_FakeInstances(), gateway).logout("clinica") is False
    assert WhatsAppQrUseCase(_FakeInstances({"clinica": "clinica"}), gateway).logout("clinica") is True
    assert ("logout", "clinica") in gateway.calls


# --- QR Code liberado por tenant (tenants.portal_whatsapp_qr_enabled) ---


def _principal(qr_enabled):
    from modules.client_portal.application.auth import ClientPrincipal

    user = TenantUser(
        id="u1",
        tenant_id="clinica",
        name="Maria",
        email="dono@clinica.com",
        password_hash="x",
        tenant_whatsapp_qr_enabled=qr_enabled,
    )
    return ClientPrincipal(user=user)


def test_rotas_do_qr_recusam_tenant_sem_qr_liberado():
    from fastapi import HTTPException

    from app.api.v1.endpoints.client_whatsapp_qr import get_qr_client

    with pytest.raises(HTTPException) as exc:
        get_qr_client(_principal(qr_enabled=False))
    assert exc.value.status_code == 403


def test_rotas_do_qr_aceitam_tenant_com_qr_liberado():
    from app.api.v1.endpoints.client_whatsapp_qr import get_qr_client

    principal = _principal(qr_enabled=True)
    assert get_qr_client(principal) is principal


def test_me_informa_se_o_qr_esta_liberado():
    from app.api.v1.endpoints.client_auth import _to_client_user

    assert _to_client_user(_principal(qr_enabled=True).user).whatsapp_qr_enabled is True
    assert _to_client_user(_principal(qr_enabled=False).user).whatsapp_qr_enabled is False
