"""EDI-140: templates do WhatsApp Oficial — domínio, use cases, botões e endpoints."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints import whatsapp_templates as endpoints
from app.core.client_auth import get_current_client
from modules.whatsapp_official.application.official_connection import NotConnectedError
from modules.whatsapp_official.application.ports import MetaRequestError, MetaUnavailableError
from modules.whatsapp_templates.application.button_replies import ButtonReplyRouter
from modules.whatsapp_templates.application.ports import TemplateConnection
from modules.whatsapp_templates.application.send_template import SendTemplateUseCase, TemplateNotApprovedError
from modules.whatsapp_templates.application.templates import (
    ListTemplateSuggestionsUseCase,
    TemplateAlreadyExistsError,
    WhatsAppTemplatesUseCase,
)
from modules.whatsapp_templates.domain.template import (
    InvalidTemplateError,
    MessageTemplate,
    NewTemplate,
    TemplateButton,
    TemplateSuggestion,
    from_meta,
    render_body,
    to_meta_components,
    to_send_components,
    validate_new_template,
)
from modules.whatsapp_templates.domain.webhook import (
    ButtonReply,
    extract_button_replies,
    extract_template_status_updates,
)

TENANT = "tenant-a"


def _new(**overrides) -> NewTemplate:
    data = dict(
        name="confirmacao_consulta",
        language="pt_BR",
        category="UTILITY",
        body="Olá, {{1}}! Sua consulta é {{2}}.",
        examples=("Maria", "amanhã às 14h"),
        buttons=(TemplateButton("Confirmar"), TemplateButton("Remarcar")),
    )
    data.update(overrides)
    return NewTemplate(**data)


# ------------------------------------------------------------------ domínio


def test_template_valido_passa_e_remove_espacos():
    result = validate_new_template(_new(name=" confirmacao_consulta ", examples=(" Maria ", "amanhã")))
    assert result.name == "confirmacao_consulta"
    assert result.examples == ("Maria", "amanhã")


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"name": "Confirmação"}, "Nome inválido"),
        ({"language": "portugues"}, "Idioma inválido"),
        ({"category": "AUTHENTICATION"}, "Categoria inválida"),
        ({"body": "  "}, "obrigatório"),
        ({"body": "Oi {{1}} e {{3}} ok", "examples": ("a", "b")}, "sequência"),
        ({"body": "{{1}}, sua consulta", "examples": ("Maria",)}, "começar nem terminar"),
        ({"examples": ("Maria",)}, "exemplo para cada variável"),
        ({"examples": ("Maria", " ")}, "exemplo para cada variável"),
        ({"buttons": tuple(TemplateButton(t) for t in ("a", "b", "c", "d"))}, "no máximo 3"),
        ({"buttons": (TemplateButton("x" * 26),)}, "até 25"),
        ({"buttons": (TemplateButton("Ok"), TemplateButton("ok"))}, "diferentes"),
        ({"buttons": (TemplateButton("Site", type="URL"),)}, "resposta rápida"),
    ],
)
def test_validacoes_do_template(overrides, message):
    with pytest.raises(InvalidTemplateError, match=message):
        validate_new_template(_new(**overrides))


def test_variavel_repetida_conta_uma_vez():
    result = validate_new_template(_new(body="Oi {{1}}, confirma {{1}} às {{2}}?", examples=("Maria", "14h")))
    assert result.examples == ("Maria", "14h")


def test_componentes_para_a_meta():
    components = to_meta_components(validate_new_template(_new()))
    assert components[0] == {
        "type": "BODY",
        "text": "Olá, {{1}}! Sua consulta é {{2}}.",
        "example": {"body_text": [["Maria", "amanhã às 14h"]]},
    }
    assert components[1] == {
        "type": "BUTTONS",
        "buttons": [{"type": "QUICK_REPLY", "text": "Confirmar"}, {"type": "QUICK_REPLY", "text": "Remarcar"}],
    }


def test_template_sem_variavel_nem_botao_so_tem_body():
    components = to_meta_components(validate_new_template(_new(body="Obrigado pelo contato.", examples=(), buttons=())))
    assert components == [{"type": "BODY", "text": "Obrigado pelo contato."}]


def test_converte_template_da_meta():
    template = from_meta(
        TENANT,
        {
            "id": "123",
            "name": "lembrete",
            "language": "pt_BR",
            "status": "REJECTED",
            "category": "utility",
            "rejected_reason": "INVALID_FORMAT",
            "components": [
                {"type": "BODY", "text": "Oi {{1}}", "example": {"body_text": [["Ana"]]}},
                {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "Ok"}]},
            ],
        },
    )
    assert template.meta_template_id == "123"
    assert template.category == "UTILITY"
    assert template.examples == ("Ana",)
    assert template.buttons == (TemplateButton("Ok"),)
    assert template.rejected_reason == "INVALID_FORMAT"


def test_motivo_none_da_meta_vira_nulo():
    assert from_meta(TENANT, {"name": "x", "rejected_reason": "NONE"}).rejected_reason is None


def test_componentes_de_envio_e_texto_renderizado():
    assert to_send_components(["Maria", "14h"], [None, "appt:42"]) == [
        {"type": "body", "parameters": [{"type": "text", "text": "Maria"}, {"type": "text", "text": "14h"}]},
        {"type": "button", "sub_type": "quick_reply", "index": "1", "parameters": [{"type": "payload", "payload": "appt:42"}]},
    ]
    assert to_send_components([]) == []
    assert render_body("Oi {{1}}, às {{2}} ({{3}})", ["Maria", "14h"]) == "Oi Maria, às 14h ({{3}})"


# ------------------------------------------------------------------ webhook


def _payload(field, value):
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": field, "value": value}]}]}


def test_extrai_atualizacao_de_status():
    updates = extract_template_status_updates(
        _payload(
            "message_template_status_update",
            {"event": "REJECTED", "message_template_id": 99, "message_template_name": "x",
             "message_template_language": "pt_BR", "reason": "INCORRECT_CATEGORY"},
        )
    )
    assert len(updates) == 1
    assert updates[0].meta_template_id == "99"
    assert updates[0].status == "REJECTED"
    assert updates[0].reason == "INCORRECT_CATEGORY"


def test_status_aprovado_sem_motivo():
    updates = extract_template_status_updates(
        _payload("message_template_status_update", {"event": "APPROVED", "message_template_id": "7", "reason": "NONE"})
    )
    assert updates[0].reason is None


def test_extrai_cliques_de_botao_e_interativo_e_ignora_texto():
    value = {
        "metadata": {"phone_number_id": "PN1"},
        "messages": [
            {"from": "5511", "id": "wamid.1", "type": "button", "button": {"text": "Confirmar", "payload": "appt:1"},
             "context": {"id": "wamid.orig"}},
            {"from": "5511", "id": "wamid.2", "type": "interactive",
             "interactive": {"type": "button_reply", "button_reply": {"id": "b2", "title": "Remarcar"}}},
            {"from": "5511", "id": "wamid.3", "type": "text", "text": {"body": "oi"}},
        ],
    }
    replies = extract_button_replies(_payload("messages", value))
    assert [(r.text, r.payload, r.context_message_id) for r in replies] == [
        ("Confirmar", "appt:1", "wamid.orig"),
        ("Remarcar", "b2", None),
    ]
    assert replies[0].phone_number_id == "PN1"


# --------------------------------------------------------------- use cases


class _Connections:
    def __init__(self, connected=True):
        self.connected = connected

    def for_tenant(self, tenant_id):
        if not self.connected:
            raise NotConnectedError()
        return TemplateConnection(tenant_id, "WABA1", "PN1", "token")


class _Gateway:
    def __init__(self):
        self.calls = []
        self.remote: list[dict] = []
        self.fail: Exception | None = None

    def list_templates(self, waba_id, access_token):
        self.calls.append(("list", waba_id))
        if self.fail:
            raise self.fail
        return self.remote

    def create_template(self, waba_id, access_token, name, language, category, components):
        self.calls.append(("create", waba_id, name, language, category, components))
        if self.fail:
            raise self.fail
        return {"id": "555", "status": "PENDING", "category": category}

    def delete_template(self, waba_id, access_token, name):
        self.calls.append(("delete", waba_id, name))
        if self.fail:
            raise self.fail

    def send_template(self, phone_number_id, access_token, to, name, language, components=None):
        self.calls.append(("send", phone_number_id, to, name, language, components))
        if self.fail:
            raise self.fail


class _Repo:
    def __init__(self):
        self.items: dict[tuple, MessageTemplate] = {}

    def list_by_tenant(self, tenant_id):
        return [t for (tid, _, _), t in sorted(self.items.items()) if tid == tenant_id]

    def get(self, tenant_id, name, language):
        return self.items.get((tenant_id, name, language))

    def upsert(self, template):
        self.items[(template.tenant_id, template.name, template.language)] = template

    def replace_all(self, tenant_id, templates):
        for key in [k for k in self.items if k[0] == tenant_id]:
            del self.items[key]
        for template in templates:
            self.upsert(template)

    def delete_by_name(self, tenant_id, name):
        for key in [k for k in self.items if k[0] == tenant_id and k[1] == name]:
            del self.items[key]

    def update_status_by_meta_id(self, meta_template_id, status, reason):
        for key, template in self.items.items():
            if template.meta_template_id == meta_template_id:
                self.items[key] = MessageTemplate(**{**template.__dict__, "status": status, "rejected_reason": reason})
                return True
        return False


def _stored(name="confirmacao_consulta", status="APPROVED", meta_id="1", tenant=TENANT):
    return MessageTemplate(tenant, name, "pt_BR", "UTILITY", status, "Oi {{1}}, às {{2}}", ("Maria", "14h"),
                           meta_template_id=meta_id)


@pytest.fixture
def gateway():
    return _Gateway()


@pytest.fixture
def repo():
    return _Repo()


@pytest.fixture
def use_case(gateway, repo):
    return WhatsAppTemplatesUseCase(_Connections(), gateway, repo)


def test_listar_sincroniza_com_a_meta_e_remove_os_que_sumiram(use_case, gateway, repo):
    repo.upsert(_stored(name="antigo"))
    repo.upsert(_stored(name="outro_tenant", tenant="tenant-b"))
    gateway.remote = [{"id": "9", "name": "novo", "language": "pt_BR", "status": "APPROVED", "category": "UTILITY",
                       "components": [{"type": "BODY", "text": "Olá"}]}]
    templates, synced = use_case.list(TENANT)
    assert synced is True
    assert [t.name for t in templates] == ["novo"]
    assert repo.get("tenant-b", "outro_tenant", "pt_BR") is not None


@pytest.mark.parametrize("error", [MetaUnavailableError("fora"), MetaRequestError("token")])
def test_listar_usa_cache_quando_a_meta_falha(use_case, gateway, repo, error):
    repo.upsert(_stored())
    gateway.fail = error
    templates, synced = use_case.list(TENANT)
    assert synced is False
    assert [t.name for t in templates] == ["confirmacao_consulta"]


def test_sem_conexao_levanta_not_connected(gateway, repo):
    with pytest.raises(NotConnectedError):
        WhatsAppTemplatesUseCase(_Connections(connected=False), gateway, repo).list(TENANT)


def test_criar_envia_para_a_meta_e_salva_pendente(use_case, gateway, repo):
    created = use_case.create(TENANT, _new())
    assert created.status == "PENDING"
    assert created.meta_template_id == "555"
    call = gateway.calls[-1]
    assert call[:5] == ("create", "WABA1", "confirmacao_consulta", "pt_BR", "UTILITY")
    assert repo.get(TENANT, "confirmacao_consulta", "pt_BR") is not None


def test_criar_invalido_nao_chama_a_meta(use_case, gateway):
    with pytest.raises(InvalidTemplateError):
        use_case.create(TENANT, _new(examples=()))
    assert gateway.calls == []


def test_criar_duplicado(use_case, gateway, repo):
    repo.upsert(_stored(status="PENDING"))
    with pytest.raises(TemplateAlreadyExistsError):
        use_case.create(TENANT, _new())
    assert gateway.calls == []


def test_recusa_da_meta_na_criacao_nao_salva(use_case, gateway, repo):
    gateway.fail = MetaRequestError("Texto inválido")
    with pytest.raises(MetaRequestError):
        use_case.create(TENANT, _new())
    assert repo.items == {}


def test_apagar_remove_na_meta_e_no_espelho(use_case, gateway, repo):
    repo.upsert(_stored())
    use_case.delete(TENANT, "confirmacao_consulta")
    assert gateway.calls[-1] == ("delete", "WABA1", "confirmacao_consulta")
    assert repo.items == {}


def test_status_do_webhook_atualiza_ou_ignora(use_case, repo):
    repo.upsert(_stored(status="PENDING", meta_id="77"))
    [update] = extract_template_status_updates(
        _payload("message_template_status_update", {"event": "REJECTED", "message_template_id": "77", "reason": "SPAM"})
    )
    assert use_case.apply_status_update(update) is True
    saved = repo.get(TENANT, "confirmacao_consulta", "pt_BR")
    assert (saved.status, saved.rejected_reason) == ("REJECTED", "SPAM")
    [unknown] = extract_template_status_updates(
        _payload("message_template_status_update", {"event": "APPROVED", "message_template_id": "404"})
    )
    assert use_case.apply_status_update(unknown) is False


class _History:
    def __init__(self, fail=False):
        self.records = []
        self.fail = fail

    def record_sent_template(self, tenant_id, to, phone_number_id, text):
        if self.fail:
            raise RuntimeError("db")
        self.records.append((tenant_id, to, phone_number_id, text))


def test_envio_de_template_aprovado_registra_no_historico(gateway, repo):
    repo.upsert(_stored())
    history = _History()
    SendTemplateUseCase(_Connections(), gateway, repo, history).execute(
        TENANT, "5511999", "confirmacao_consulta", "pt_BR", ["Maria", "14h"], ["appt:1"]
    )
    send = gateway.calls[-1]
    assert send[:5] == ("send", "PN1", "5511999", "confirmacao_consulta", "pt_BR")
    assert send[5][0]["parameters"][0]["text"] == "Maria"
    assert history.records == [(TENANT, "5511999", "PN1", "Oi Maria, às 14h")]


@pytest.mark.parametrize("status", ["PENDING", "REJECTED", None])
def test_envio_recusa_template_nao_aprovado(gateway, repo, status):
    if status:
        repo.upsert(_stored(status=status))
    with pytest.raises(TemplateNotApprovedError):
        SendTemplateUseCase(_Connections(), gateway, repo, _History()).execute(
            TENANT, "5511", "confirmacao_consulta", "pt_BR", ["a", "b"]
        )
    assert gateway.calls == []


def test_falha_no_historico_nao_desfaz_o_envio(gateway, repo):
    repo.upsert(_stored())
    SendTemplateUseCase(_Connections(), gateway, repo, _History(fail=True)).execute(
        TENANT, "5511", "confirmacao_consulta", "pt_BR", ["a", "b"]
    )
    assert gateway.calls[-1][0] == "send"


# ------------------------------------------------------------------ botões


def _reply():
    return ButtonReply("PN1", "5511", "wamid.1", "Confirmar", "appt:1", "wamid.orig")


def test_router_sem_handler_deixa_para_a_ia():
    assert ButtonReplyRouter().dispatch(TENANT, _reply()) is False


def test_router_usa_o_primeiro_handler_que_assume_e_ignora_handler_com_defeito():
    class Broken:
        def handle(self, tenant_id, reply):
            raise RuntimeError("bug")

    class Ignores:
        def handle(self, tenant_id, reply):
            return False

    class Takes:
        def __init__(self):
            self.seen = []

        def handle(self, tenant_id, reply):
            self.seen.append(reply.payload)
            return True

    takes = Takes()
    router = ButtonReplyRouter([Broken(), Ignores()])
    router.register(takes)
    assert router.dispatch(TENANT, _reply()) is True
    assert takes.seen == ["appt:1"]


# --------------------------------------------------------------- endpoints


class _Suggestions:
    def list_active(self):
        return [TemplateSuggestion("appointment_confirmation", "Confirmação de consulta", "confirmacao_consulta",
                                   "pt_BR", "UTILITY", "Olá, {{1}}!", ("Maria",), (TemplateButton("Confirmar"),))]


@pytest.fixture
def client(gateway, repo, monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "admin-key")
    app = FastAPI()
    app.include_router(endpoints.client_router, prefix="/api/v1")
    app.include_router(endpoints.admin_router, prefix="/api/v1")
    app.include_router(endpoints.admin_suggestions_router, prefix="/api/v1")
    connections = _Connections()
    app.dependency_overrides[endpoints.get_templates_use_case] = lambda: WhatsAppTemplatesUseCase(
        connections, gateway, repo
    )
    app.dependency_overrides[endpoints.get_suggestions_use_case] = lambda: ListTemplateSuggestionsUseCase(_Suggestions())
    app.dependency_overrides[get_current_client] = lambda: SimpleNamespace(tenant_id=TENANT)
    test_client = TestClient(app)
    test_client.connections = connections
    return test_client


_BODY = {
    "name": "confirmacao_consulta",
    "language": "pt_BR",
    "category": "UTILITY",
    "body": "Olá, {{1}}! Sua consulta é {{2}}.",
    "examples": ["Maria", "amanhã"],
    "buttons": [{"type": "QUICK_REPLY", "text": "Confirmar"}],
}


def test_portal_cria_lista_e_apaga(client, gateway):
    created = client.post("/api/v1/client/whatsapp-official/templates", json=_BODY)
    assert created.status_code == 201
    assert created.json()["status"] == "PENDING"

    gateway.remote = [{"id": "555", "name": "confirmacao_consulta", "language": "pt_BR", "status": "APPROVED",
                       "category": "UTILITY", "components": [{"type": "BODY", "text": _BODY["body"]}]}]
    listed = client.get("/api/v1/client/whatsapp-official/templates").json()
    assert listed["synced"] is True
    assert listed["templates"][0]["status"] == "APPROVED"

    assert client.delete("/api/v1/client/whatsapp-official/templates/confirmacao_consulta").status_code == 204


def test_portal_erros(client, gateway, repo):
    assert client.post("/api/v1/client/whatsapp-official/templates", json={**_BODY, "examples": []}).status_code == 422
    client.post("/api/v1/client/whatsapp-official/templates", json=_BODY)
    assert client.post("/api/v1/client/whatsapp-official/templates", json=_BODY).status_code == 409

    gateway.fail = MetaRequestError("Conteúdo não permitido")
    response = client.post("/api/v1/client/whatsapp-official/templates", json={**_BODY, "name": "outro"})
    assert response.status_code == 422
    assert "Conteúdo não permitido" in response.json()["detail"]

    gateway.fail = MetaUnavailableError("timeout")
    assert client.delete("/api/v1/client/whatsapp-official/templates/outro").status_code == 502

    client.connections.connected = False
    assert client.get("/api/v1/client/whatsapp-official/templates").status_code == 404


def test_portal_e_admin_listam_modelos_sugeridos(client):
    suggestions = client.get("/api/v1/client/whatsapp-official/template-suggestions").json()
    assert suggestions[0]["key"] == "appointment_confirmation"
    assert suggestions[0]["buttons"] == [{"type": "QUICK_REPLY", "text": "Confirmar"}]
    admin = client.get("/api/v1/whatsapp-template-suggestions", headers={"X-Admin-Key": "admin-key"})
    assert admin.status_code == 200


def test_admin_exige_chave_e_opera_no_tenant_da_rota(client, repo):
    assert client.get(f"/api/v1/tenants/{TENANT}/whatsapp-templates").status_code == 401
    headers = {"X-Admin-Key": "admin-key"}
    created = client.post("/api/v1/tenants/tenant-b/whatsapp-templates", json=_BODY, headers=headers)
    assert created.status_code == 201
    assert repo.get("tenant-b", "confirmacao_consulta", "pt_BR") is not None
    assert client.delete("/api/v1/tenants/tenant-b/whatsapp-templates/confirmacao_consulta", headers=headers).status_code == 204
