"""Controle de conversa (EDI-134): pausa humana, anti-loop, opt-out e histórico externo."""
from datetime import datetime, timedelta, timezone

import pytest

from modules.conversation_control.application.conversation_guard import (
    ACTION_BLOCKED,
    ACTION_HOLD,
    ACTION_REPLY,
    Conversation,
    ConversationGuardUseCase,
)
from modules.conversation_control.application.conversation_settings import (
    ConversationSettingsUseCase,
    FieldNotEditableError,
)
from modules.conversation_control.application.ports import TenantNotFoundError
from modules.conversation_control.domain.message_origin import classify_evolution_from_me
from modules.conversation_control.domain.opt_out import is_opt_out_request
from modules.conversation_control.domain.paused_contact import PausedContact
from modules.conversation_control.domain.settings import ConversationSettings, SettingOutOfRangeError
from modules.whatsapp_official.domain.webhook import extract_message_echoes

NOW = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
CONVERSATION = Conversation(tenant_id="t1", phone="5511999998888", base_thread_id="t1:5511999998888", active_thread_id="t1:5511999998888#a")


class _Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


class _FakeSettings:
    def __init__(self, settings: ConversationSettings | None = None, exists: bool = True):
        self.settings = settings or ConversationSettings()
        self.exists = exists

    def get(self, tenant_id):
        return self.settings if self.exists else None

    def save(self, tenant_id, settings):
        self.settings = settings


class _FakePaused:
    def __init__(self, clock):
        self.rows: dict[tuple[str, str], PausedContact] = {}
        self.clock = clock

    def get(self, tenant_id, phone):
        return self.rows.get((tenant_id, phone))

    def upsert(self, tenant_id, phone, reason, paused_until):
        self.rows[(tenant_id, phone)] = PausedContact(
            tenant_id, phone, reason, paused_until, created_at=self.clock(), updated_at=self.clock()
        )

    def list_active(self, tenant_id, now):
        return [c for (t, _), c in self.rows.items() if t == tenant_id and c.is_active(now)]

    def delete(self, tenant_id, phone, reason=None):
        current = self.rows.get((tenant_id, phone))
        if current is None or (reason is not None and current.reason != reason):
            return False
        del self.rows[(tenant_id, phone)]
        return True


class _FakeLog:
    def __init__(self, clock):
        self.clock = clock
        self.rows: list[dict] = []

    def save_message(self, message, pending_context=False):
        self.rows.append({"message": message, "pending": pending_context, "at": self.clock()})
        return self.clock()

    def claim_pending_context(self, tenant_id, base_thread_id):
        claimed = [r for r in self.rows if r["pending"] and r["message"].base_thread_id == base_thread_id]
        for row in claimed:
            row["pending"] = False
        return [r["message"] for r in claimed]

    def count_since(self, tenant_id, base_thread_id, source, since):
        return sum(
            1
            for r in self.rows
            if r["message"].base_thread_id == base_thread_id and r["message"].source == source and r["at"] >= since
        )

    def exists_with_content_since(self, tenant_id, base_thread_id, source, content, since):
        return any(
            r["message"].source == source and r["message"].content == content and r["at"] >= since for r in self.rows
        )

    def add_ai_reply(self, text):
        from modules.conversation_history.domain.conversation_message import ConversationMessage

        self.save_message(
            ConversationMessage("t1", CONVERSATION.base_thread_id, CONVERSATION.active_thread_id, "ai", text)
        )


class _FakeNotifier:
    def __init__(self):
        self.calls = []

    def notify_anti_loop(self, tenant_id, phone, replies, settings):
        self.calls.append((tenant_id, phone, replies))


@pytest.fixture
def env():
    clock = _Clock()
    settings = _FakeSettings()
    paused = _FakePaused(clock)
    log = _FakeLog(clock)
    notifier = _FakeNotifier()
    guard = ConversationGuardUseCase(settings, paused, log, notifier, now=clock)
    return clock, settings, paused, log, notifier, guard


# --- domínio -----------------------------------------------------------------


@pytest.mark.parametrize("text", ["Sair", "PARAR", "não quero mais receber mensagens", "  stop! "])
def test_opt_out_reconhece_pedidos(text):
    assert is_opt_out_request(text)


@pytest.mark.parametrize("text", ["não quero", "quero sair às 18h", "pode parar de me lembrar amanhã?", "cancelar"])
def test_opt_out_nao_confunde_mensagens_normais(text):
    assert not is_opt_out_request(text)


def test_classificacao_da_mensagem_da_empresa():
    assert classify_evolution_from_me("android", matches_recent_ai_reply=True) == "ai"
    assert classify_evolution_from_me("ios", matches_recent_ai_reply=False) == "human"
    assert classify_evolution_from_me("web", matches_recent_ai_reply=False) == "external"
    assert classify_evolution_from_me(None, matches_recent_ai_reply=False) == "external"


def test_settings_valida_intervalos():
    with pytest.raises(SettingOutOfRangeError):
        ConversationSettings().with_changes({"human_takeover_grace_minutes": 61})
    assert ConversationSettings().with_changes({"auto_reply_max_count": 20}).auto_reply_max_count == 20


# --- pausa humana ------------------------------------------------------------


def test_humano_no_celular_pausa_e_lead_fica_retido(env):
    clock, _, paused, log, _, guard = env

    assert guard.on_business_message(CONVERSATION, "Oi, aqui é o João", device_source="android") == "human"
    pause = paused.get("t1", CONVERSATION.phone)
    assert pause.reason == "human_takeover"
    assert pause.paused_until == NOW + timedelta(minutes=30)

    clock.now = NOW + timedelta(minutes=1)
    decision = guard.on_lead_message(CONVERSATION, "Oi João, quero remarcar")
    assert decision.action == ACTION_HOLD
    assert decision.grace_minutes == 5


def test_ia_reassume_se_humano_nao_responde_no_grace(env):
    clock, _, paused, log, _, guard = env
    guard.on_business_message(CONVERSATION, "Oi, aqui é o João", device_source="ios")
    clock.now = NOW + timedelta(minutes=1)
    decision = guard.on_lead_message(CONVERSATION, "Quero remarcar")

    clock.now = NOW + timedelta(minutes=6)
    assert guard.should_resume_after_grace(CONVERSATION, decision.received_at) is True
    assert paused.get("t1", CONVERSATION.phone) is None

    context = guard.claim_pending_context(CONVERSATION)
    assert [(m.source, m.content) for m in context] == [("human", "Oi, aqui é o João"), ("lead", "Quero remarcar")]
    assert guard.claim_pending_context(CONVERSATION) == []


def test_ia_nao_reassume_se_humano_respondeu(env):
    clock, _, paused, _, _, guard = env
    guard.on_business_message(CONVERSATION, "Oi", device_source="android")
    clock.now = NOW + timedelta(minutes=1)
    decision = guard.on_lead_message(CONVERSATION, "Quero remarcar")
    clock.now = NOW + timedelta(minutes=2)
    guard.on_business_message(CONVERSATION, "Claro, qual dia?", device_source="android")

    clock.now = NOW + timedelta(minutes=6)
    assert guard.should_resume_after_grace(CONVERSATION, decision.received_at) is False
    assert paused.get("t1", CONVERSATION.phone).paused_until == NOW + timedelta(minutes=32)


def test_midia_do_humano_tambem_segura_a_ia(env):
    clock, _, _, log, _, guard = env
    guard.on_business_message(CONVERSATION, "Oi", device_source="android")
    clock.now = NOW + timedelta(minutes=1)
    decision = guard.on_lead_message(CONVERSATION, "Manda o endereço")
    clock.now = NOW + timedelta(minutes=2)
    guard.on_business_message(CONVERSATION, "", device_source="android")

    clock.now = NOW + timedelta(minutes=6)
    assert guard.should_resume_after_grace(CONVERSATION, decision.received_at) is False


def test_pausa_expirada_ia_volta_ao_normal(env):
    clock, _, _, _, _, guard = env
    guard.on_business_message(CONVERSATION, "Oi", device_source="android")
    clock.now = NOW + timedelta(minutes=31)
    assert guard.on_lead_message(CONVERSATION, "Oi de novo").action == ACTION_REPLY


def test_eco_da_propria_ia_nao_pausa(env):
    _, _, paused, log, _, guard = env
    log.add_ai_reply("Olá! Como posso ajudar?")
    assert guard.on_business_message(CONVERSATION, "Olá! Como posso ajudar?", device_source="web") == "ai"
    assert paused.get("t1", CONVERSATION.phone) is None


# --- histórico externo -------------------------------------------------------


def test_mensagem_externa_so_e_salva_com_a_flag(env):
    _, settings, paused, log, _, guard = env
    assert guard.on_business_message(CONVERSATION, "Promoção de hoje!", device_source="web") == "external"
    assert log.rows == []
    assert paused.get("t1", CONVERSATION.phone) is None

    settings.settings = ConversationSettings(save_external_messages=True)
    guard.on_business_message(CONVERSATION, "Promoção de hoje!", device_source="web")
    assert [(r["message"].source, r["pending"]) for r in log.rows] == [("external", True)]


def test_template_enviado_vira_contexto_sem_pausar_nem_contar_no_anti_loop(env):
    """EDI-140: mensagem de template fica pendente para a IA e não é resposta da IA."""
    _, _, paused, log, _, guard = env
    guard.record_template_message(CONVERSATION, "Olá, Maria! Sua consulta é amanhã.")
    assert [(r["message"].role, r["message"].source, r["pending"]) for r in log.rows] == [("ai", "template", True)]
    assert paused.get("t1", CONVERSATION.phone) is None
    assert log.count_since("t1", CONVERSATION.base_thread_id, "ai", datetime.min.replace(tzinfo=timezone.utc)) == 0


# --- anti-loop e opt-out -----------------------------------------------------


def test_anti_loop_pausa_e_notifica(env):
    _, _, paused, log, notifier, guard = env
    for i in range(5):
        log.add_ai_reply(f"resposta {i}")

    decision = guard.on_lead_message(CONVERSATION, "Olá, sou um robô")
    assert decision.action == ACTION_BLOCKED
    assert decision.reason == "anti_loop"
    assert paused.get("t1", CONVERSATION.phone).paused_until == NOW + timedelta(hours=12)
    assert notifier.calls == [("t1", CONVERSATION.phone, 5)]
    assert guard.on_lead_message(CONVERSATION, "Olá de novo").action == ACTION_BLOCKED


def test_opt_out_bloqueia_para_sempre_e_humano_nao_sobrescreve(env):
    clock, _, paused, _, _, guard = env
    assert guard.on_lead_message(CONVERSATION, "Sair").action == ACTION_BLOCKED
    guard.on_business_message(CONVERSATION, "Tudo bem", device_source="android")
    assert paused.get("t1", CONVERSATION.phone).reason == "opt_out"

    clock.now = NOW + timedelta(days=30)
    assert guard.on_lead_message(CONVERSATION, "Oi").reason == "opt_out"


# --- configurações -----------------------------------------------------------


def test_cliente_so_altera_tempos_da_pausa():
    clock = _Clock()
    use_case = ConversationSettingsUseCase(_FakeSettings(), _FakePaused(clock))
    updated = use_case.update_by_client("t1", {"human_takeover_pause_minutes": 45})
    assert updated.human_takeover_pause_minutes == 45

    with pytest.raises(FieldNotEditableError):
        use_case.update_by_client("t1", {"auto_reply_max_count": 10})


def test_tenant_inexistente():
    use_case = ConversationSettingsUseCase(_FakeSettings(exists=False), _FakePaused(_Clock()))
    with pytest.raises(TenantNotFoundError):
        use_case.get("nope")


def test_reativar_contato():
    clock = _Clock()
    paused = _FakePaused(clock)
    paused.upsert("t1", "5511", "anti_loop", datetime.now(timezone.utc) + timedelta(hours=1))
    use_case = ConversationSettingsUseCase(_FakeSettings(), paused)
    assert [c.phone for c in use_case.list_paused_contacts("t1")] == ["5511"]
    assert use_case.reactivate_contact("t1", "5511") is True
    assert use_case.reactivate_contact("t1", "5511") is False


# --- Meta: eco do app WhatsApp Business --------------------------------------


def test_extrai_ecos_do_app_whatsapp_business():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "smb_message_echoes",
                        "value": {
                            "metadata": {"phone_number_id": "123"},
                            "message_echoes": [
                                {"from": "5511000", "to": "5511999", "id": "wamid.1", "type": "text", "text": {"body": "Oi"}},
                                {"from": "5511000", "to": "5511999", "id": "wamid.2", "type": "image"},
                            ],
                        },
                    }
                ]
            }
        ],
    }
    echoes = extract_message_echoes(payload)
    assert [(e.contact_phone, e.text) for e in echoes] == [("5511999", "Oi"), ("5511999", "")]
