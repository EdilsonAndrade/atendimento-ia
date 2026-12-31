"""WhatsApp Oficial via Meta Cloud API (EDI-133): conexão, desconexão e webhook."""
import hashlib
import hmac
import json
from datetime import datetime, timezone

import pytest
from cryptography.fernet import Fernet

from modules.whatsapp_official.application.official_connection import (
    AlreadyConnectedError,
    NoApprovedTemplateError,
    NotConnectedError,
    PhoneNumberInUseError,
    WhatsAppOfficialUseCase,
)
from modules.whatsapp_official.application.ports import (
    MetaInvalidCodeError,
    MetaRequestError,
    MetaUnavailableError,
    PhoneNumberInfo,
)
from modules.whatsapp_official.domain.connection import OfficialConnection
from modules.whatsapp_official.domain.webhook import (
    extract_delivery_statuses,
    extract_text_messages,
    is_valid_signature,
)
from modules.whatsapp_official.infrastructure.fernet_token_cipher import (
    FernetTokenCipher,
    TokenCipherNotConfiguredError,
)
from modules.whatsapp_templates.domain.template import MessageTemplate

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc)


class _FakeRepository:
    def __init__(self):
        self.rows: dict[str, OfficialConnection] = {}

    def get_by_tenant(self, tenant_id):
        return self.rows.get(tenant_id)

    def get_by_phone_number_id(self, phone_number_id):
        return next((c for c in self.rows.values() if c.phone_number_id == phone_number_id), None)

    def save(self, connection):
        self.rows[connection.tenant_id] = connection

    def delete(self, tenant_id):
        self.rows.pop(tenant_id, None)


class _FakeGateway:
    def __init__(self):
        self.calls: list[tuple] = []
        self.fail_on: dict[str, Exception] = {}

    def _call(self, name, *args):
        self.calls.append((name, *args))
        if name in self.fail_on:
            raise self.fail_on[name]

    def exchange_code(self, code):
        self._call("exchange_code", code)
        return "business-token"

    def get_phone_number(self, phone_number_id, access_token):
        self._call("get_phone_number", phone_number_id, access_token)
        return PhoneNumberInfo("+55 11 91234-5678", "Clínica Demo", "GREEN")

    def register_phone(self, phone_number_id, access_token, pin):
        self._call("register_phone", phone_number_id, access_token, pin)

    def deregister_phone(self, phone_number_id, access_token):
        self._call("deregister_phone", phone_number_id, access_token)

    def subscribe_app(self, waba_id, access_token):
        self._call("subscribe_app", waba_id, access_token)

    def unsubscribe_app(self, waba_id, access_token):
        self._call("unsubscribe_app", waba_id, access_token)

    def send_text(self, phone_number_id, access_token, to, text):
        self._call("send_text", phone_number_id, access_token, to, text)

    def send_template(self, phone_number_id, access_token, to, name, language, components=None):
        self._call("send_template", phone_number_id, access_token, to, name, language, components)

    def mark_read_with_typing(self, phone_number_id, access_token, message_id):
        self._call("mark_read_with_typing", phone_number_id, access_token, message_id)

    def names(self):
        return [call[0] for call in self.calls]


@pytest.fixture
def cipher():
    return FernetTokenCipher(Fernet.generate_key().decode())


@pytest.fixture
def repo():
    return _FakeRepository()


@pytest.fixture
def gateway():
    return _FakeGateway()


@pytest.fixture
def use_case(repo, gateway, cipher):
    return WhatsAppOfficialUseCase(repo, gateway, cipher, clock=lambda: NOW)


def test_conectar_coexistencia_nao_registra_numero_e_criptografa_token(use_case, repo, gateway, cipher):
    connection = use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")

    assert connection.is_connected
    assert connection.display_phone_number == "+55 11 91234-5678"
    assert connection.connected_at == NOW
    assert gateway.names() == ["exchange_code", "get_phone_number", "subscribe_app"]
    saved = repo.rows["clinica"]
    assert saved.access_token_encrypted != "business-token"
    assert cipher.decrypt(saved.access_token_encrypted) == "business-token"
    assert saved.pin_encrypted is None


def test_conectar_numero_novo_registra_com_pin_de_6_digitos(use_case, repo, gateway, cipher):
    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "cloud_api")

    register = next(call for call in gateway.calls if call[0] == "register_phone")
    pin = register[3]
    assert len(pin) == 6 and pin.isdigit()
    assert cipher.decrypt(repo.rows["clinica"].pin_encrypted) == pin


def test_codigo_invalido_nao_salva_nada(use_case, repo, gateway):
    gateway.fail_on["exchange_code"] = MetaInvalidCodeError("expired")

    with pytest.raises(MetaInvalidCodeError):
        use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")
    assert repo.rows == {}


def test_falha_da_meta_apos_trocar_codigo_salva_status_de_erro(use_case, repo, gateway):
    gateway.fail_on["subscribe_app"] = MetaRequestError("Permissão negada")

    with pytest.raises(MetaRequestError):
        use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")
    assert repo.rows["clinica"].status == "error"
    assert use_case.status("clinica").error_message == "Permissão negada"

    # Depois de um erro o cliente pode tentar de novo.
    gateway.fail_on.clear()
    assert use_case.connect("clinica", "code-2", "waba-1", "pn-1", "coexistence").is_connected


def test_tenant_ja_conectado_recebe_409(use_case):
    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")

    with pytest.raises(AlreadyConnectedError):
        use_case.connect("clinica", "code-2", "waba-2", "pn-2", "coexistence")


def test_numero_ja_conectado_em_outro_tenant(use_case):
    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")

    with pytest.raises(PhoneNumberInUseError):
        use_case.connect("outra", "code-2", "waba-1", "pn-1", "coexistence")


def test_status_sem_conexao_e_conectado(use_case):
    assert use_case.status("clinica").provider == "evolution"
    assert use_case.status("clinica").status == "not_connected"

    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")
    status = use_case.status("clinica")
    assert (status.provider, status.status, status.quality_rating) == ("meta_cloud", "connected", "GREEN")


def test_status_continua_conectado_se_a_meta_falhar_na_qualidade(use_case, gateway):
    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")
    gateway.fail_on["get_phone_number"] = MetaUnavailableError("timeout")

    status = use_case.status("clinica")
    assert status.status == "connected"
    assert status.quality_rating is None


class _FakeTemplates:
    def __init__(self, *templates):
        self.templates = list(templates)

    def list_by_tenant(self, tenant_id):
        return [t for t in self.templates if t.tenant_id == tenant_id]


def _template(name, category="UTILITY", status="APPROVED", body="Oi", examples=()):
    return MessageTemplate("clinica", name, "pt_BR", category, status, body, examples)


def test_mensagem_de_teste_usa_template_aprovado_do_tenant(repo, gateway, cipher):
    templates = _FakeTemplates(
        _template("hello_world"),
        _template("promocao", category="MARKETING"),
        _template("pendente", status="PENDING"),
        _template("confirmacao", body="Olá, {{1}}! {{2}} em {{3}}", examples=("Ana", "Clínica")),
    )
    use_case = WhatsAppOfficialUseCase(repo, gateway, cipher, templates=templates)
    with pytest.raises(NotConnectedError):
        use_case.send_test_message("clinica", "5511999998888")

    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")
    use_case.send_test_message("clinica", "5511999998888")
    assert gateway.calls[-1] == (
        "send_template", "pn-1", "business-token", "5511999998888", "confirmacao", "pt_BR",
        [{"type": "body", "parameters": [
            {"type": "text", "text": "Ana"},
            {"type": "text", "text": "Clínica"},
            {"type": "text", "text": "Teste"},
        ]}],
    )


def test_mensagem_de_teste_sem_template_aprovado_nao_chama_a_meta(repo, gateway, cipher):
    # O hello_world não conta: a Meta recusa em número próprio (131058).
    use_case = WhatsAppOfficialUseCase(repo, gateway, cipher, templates=_FakeTemplates(_template("hello_world")))
    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")
    with pytest.raises(NoApprovedTemplateError):
        use_case.send_test_message("clinica", "5511999998888")
    assert all(call[0] != "send_template" for call in gateway.calls)


def test_status_de_entrega_traz_o_motivo_da_falha():
    def payload(*statuses):
        return {"object": "whatsapp_business_account", "entry": [{"changes": [{
            "field": "messages",
            "value": {"metadata": {"phone_number_id": "pn-1"}, "statuses": list(statuses)},
        }]}]}

    failed, read = extract_delivery_statuses(payload(
        {"id": "wamid.1", "status": "failed", "recipient_id": "5511999998888", "errors": [
            {"code": 131026, "title": "Message undeliverable", "error_data": {"details": "Número sem WhatsApp"}}]},
        {"id": "wamid.2", "status": "read", "recipient_id": "5511999998888"},
        {"status": "sent"},  # sem id: ignorado
    ))
    assert failed.failed and failed.error == "131026: Número sem WhatsApp"
    assert failed.recipient_phone == "5511999998888"
    assert not read.failed and read.error is None
    assert extract_delivery_statuses({"object": "page"}) == []


def test_desconectar_coexistencia_so_cancela_assinatura(use_case, repo, gateway):
    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")
    gateway.calls.clear()

    assert use_case.disconnect("clinica") == []
    assert gateway.names() == ["unsubscribe_app"]
    assert repo.rows == {}


def test_desconectar_numero_novo_faz_deregister_e_remove_mesmo_com_falha(use_case, repo, gateway):
    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "cloud_api")
    gateway.fail_on["deregister_phone"] = MetaUnavailableError("timeout")

    failures = use_case.disconnect("clinica")
    assert len(failures) == 1 and failures[0].startswith("deregister_phone")
    assert repo.rows == {}

    with pytest.raises(NotConnectedError):
        use_case.disconnect("clinica")


def test_resolve_inbound_so_para_conexao_ativa(use_case, gateway):
    assert use_case.resolve_inbound("pn-1") is None

    use_case.connect("clinica", "code-1", "waba-1", "pn-1", "coexistence")
    target = use_case.resolve_inbound("pn-1")
    assert (target.tenant_id, target.access_token) == ("clinica", "business-token")


def test_cifra_rejeita_chave_ausente():
    with pytest.raises(TokenCipherNotConfiguredError):
        FernetTokenCipher("")


# --- Webhook ---------------------------------------------------------------


def _signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_assinatura_do_webhook():
    body = b'{"object":"whatsapp_business_account"}'

    assert is_valid_signature("app-secret", body, _signature("app-secret", body))
    assert not is_valid_signature("app-secret", body, _signature("outro", body))
    assert not is_valid_signature("app-secret", body, None)
    assert not is_valid_signature("", body, _signature("", body))


def _payload(messages, field="messages"):
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": field,
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "5511912345678", "phone_number_id": "pn-1"},
                            "messages": messages,
                        },
                    }
                ],
            }
        ],
    }


def test_extrai_apenas_mensagens_de_texto():
    payload = _payload(
        [
            {"from": "5511999998888", "id": "wamid.1", "type": "text", "text": {"body": "Oi, quero agendar"}},
            {"from": "5511999998888", "id": "wamid.2", "type": "image", "image": {"id": "img"}},
        ]
    )

    messages = extract_text_messages(json.loads(json.dumps(payload)))
    assert len(messages) == 1
    assert (messages[0].phone_number_id, messages[0].sender_phone, messages[0].text, messages[0].message_id) == (
        "pn-1",
        "5511999998888",
        "Oi, quero agendar",
        "wamid.1",
    )


def test_ignora_status_e_echoes_do_app():
    status_only = _payload([])
    status_only["entry"][0]["changes"][0]["value"]["statuses"] = [{"id": "wamid.1", "status": "delivered"}]
    echoes = _payload(
        [{"from": "5511912345678", "id": "wamid.3", "type": "text", "text": {"body": "resposta humana"}}],
        field="smb_message_echoes",
    )

    assert extract_text_messages(status_only) == []
    assert extract_text_messages(echoes) == []
    assert extract_text_messages({"object": "page"}) == []
