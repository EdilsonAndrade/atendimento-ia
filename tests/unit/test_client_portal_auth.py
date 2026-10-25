"""Portal do cliente (EDI-131): senhas, login, sessão e redefinição de senha."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from modules.client_portal.application.auth import (
    AccountLockedError,
    AuthenticateClientUseCase,
    ChangePasswordUseCase,
    InactiveUserError,
    InvalidCredentialsError,
    InvalidResetTokenError,
    LoginUseCase,
    PasswordChangeRequiredError,
    RequestPasswordResetUseCase,
    ResetPasswordUseCase,
    WrongCurrentPasswordError,
)
from modules.client_portal.application.ports import InvalidClientTokenError
from modules.client_portal.domain.passwords import (
    WeakPasswordError,
    generate_temporary_password,
    hash_password,
    hash_reset_token,
    validate_password_strength,
    verify_password,
)
from modules.client_portal.domain.tenant_user import TenantUser
from modules.client_portal.infrastructure.jwt_client_token import (
    ClientTokenNotConfiguredError,
    JwtClientTokenIssuer,
)

NOW = datetime(2026, 10, 25, 12, 0, 0, tzinfo=timezone.utc)
PASSWORD = "SenhaForte1"


def _user(**overrides) -> TenantUser:
    base = TenantUser(
        id="11111111-1111-1111-1111-111111111111",
        tenant_id="clinica",
        name="Maria",
        email="dono@clinica.com",
        password_hash=hash_password(PASSWORD),
        must_change_password=False,
        tenant_name="Clínica Demo",
    )
    return replace(base, **overrides)


class _FakeRepository:
    def __init__(self, users=()):
        self.users = {user.id: user for user in users}
        self.reset_tokens = {}
        self.sent = []

    def get_by_id(self, user_id):
        return self.users.get(user_id)

    def get_by_email(self, email):
        return next((u for u in self.users.values() if u.email.lower() == email.lower()), None)

    def register_failed_login(self, user_id, failed_attempts, locked_until):
        user = self.users[user_id]
        self.users[user_id] = replace(user, failed_attempts=failed_attempts, locked_until=locked_until)

    def register_successful_login(self, user_id, now):
        user = self.users[user_id]
        self.users[user_id] = replace(user, failed_attempts=0, locked_until=None, last_login_at=now)

    def set_password(self, user_id, password_hash, must_change_password):
        user = self.users[user_id]
        self.users[user_id] = replace(
            user,
            password_hash=password_hash,
            must_change_password=must_change_password,
            failed_attempts=0,
            locked_until=None,
            token_version=user.token_version + 1,
        )

    def save_reset_token(self, user_id, token_hash, expires_at):
        self.reset_tokens[token_hash] = {"user_id": user_id, "expires_at": expires_at, "used": False}

    def consume_reset_token(self, token_hash, now):
        entry = self.reset_tokens.get(token_hash)
        if entry is None or entry["used"] or entry["expires_at"] <= now:
            return None
        entry["used"] = True
        return entry["user_id"]


class _FakeEmailSender:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, body):
        self.sent.append((to, subject, body))


@pytest.fixture
def issuer():
    return JwtClientTokenIssuer(secret="segredo-do-portal-para-testes-unitarios", expires_in=3600)


# --- senhas --------------------------------------------------------------------


def test_hash_e_verificacao_de_senha():
    stored = hash_password(PASSWORD)
    assert stored.startswith("scrypt$")
    assert verify_password(PASSWORD, stored)
    assert not verify_password("outraSenha1", stored)
    assert not verify_password(PASSWORD, "hash-corrompido")


@pytest.mark.parametrize("weak", ["curta1", "somenteletras", "1234567890"])
def test_politica_de_senha_rejeita_fracas(weak):
    with pytest.raises(WeakPasswordError):
        validate_password_strength(weak)


def test_senha_temporaria_cumpre_a_politica():
    for _ in range(50):
        validate_password_strength(generate_temporary_password())


# --- login ---------------------------------------------------------------------


def test_login_com_sucesso_emite_token(issuer):
    repo = _FakeRepository([_user()])
    result = LoginUseCase(repo, issuer, clock=lambda: NOW).execute("DONO@clinica.com", PASSWORD)

    claims = issuer.decode(result.access_token)
    assert claims.tenant_id == "clinica"
    assert result.user.tenant_name == "Clínica Demo"
    assert repo.users[result.user.id].last_login_at == NOW


def test_login_email_inexistente_e_senha_errada_dao_o_mesmo_erro(issuer):
    repo = _FakeRepository([_user()])
    use_case = LoginUseCase(repo, issuer, clock=lambda: NOW)

    with pytest.raises(InvalidCredentialsError):
        use_case.execute("ninguem@x.com", PASSWORD)
    with pytest.raises(InvalidCredentialsError):
        use_case.execute("dono@clinica.com", "errada123")


def test_bloqueia_apos_cinco_erros_por_quinze_minutos(issuer):
    user = _user()
    repo = _FakeRepository([user])
    use_case = LoginUseCase(repo, issuer, clock=lambda: NOW)

    for _ in range(4):
        with pytest.raises(InvalidCredentialsError):
            use_case.execute(user.email, "errada123")
    with pytest.raises(AccountLockedError):
        use_case.execute(user.email, "errada123")

    # Mesmo com a senha certa, segue bloqueado até o fim da janela.
    with pytest.raises(AccountLockedError):
        use_case.execute(user.email, PASSWORD)

    later = LoginUseCase(repo, issuer, clock=lambda: NOW + timedelta(minutes=16))
    assert later.execute(user.email, PASSWORD).access_token


def test_usuario_inativo_so_e_revelado_com_senha_correta(issuer):
    repo = _FakeRepository([_user(is_active=False)])
    use_case = LoginUseCase(repo, issuer, clock=lambda: NOW)

    with pytest.raises(InvalidCredentialsError):
        use_case.execute("dono@clinica.com", "errada123")
    with pytest.raises(InactiveUserError):
        use_case.execute("dono@clinica.com", PASSWORD)


# --- sessão --------------------------------------------------------------------


def test_segredo_curto_e_tratado_como_nao_configurado():
    with pytest.raises(ClientTokenNotConfiguredError):
        JwtClientTokenIssuer(secret="curto")


def test_token_do_widget_nao_abre_o_portal(issuer):
    """O JWT do widget de chat também traz tenant_id, mas usa outro segredo e não tem `aud`."""
    widget_token = jwt.encode({"tenant_id": "clinica"}, "mudar_senha_123", algorithm="HS256")
    with pytest.raises(InvalidClientTokenError):
        issuer.decode(widget_token)


def test_token_revogado_apos_troca_de_senha(issuer):
    user = _user()
    repo = _FakeRepository([user])
    old_token = issuer.issue(user)

    result = ChangePasswordUseCase(repo, issuer).execute(user, PASSWORD, "NovaSenha2026")
    authenticate = AuthenticateClientUseCase(repo, issuer)

    with pytest.raises(InvalidClientTokenError):
        authenticate.execute(old_token)
    assert authenticate.execute(result.access_token).tenant_id == "clinica"


def test_senha_temporaria_bloqueia_rotas_do_portal_ate_trocar(issuer):
    user = _user(must_change_password=True)
    repo = _FakeRepository([user])
    token = issuer.issue(user)
    authenticate = AuthenticateClientUseCase(repo, issuer)

    with pytest.raises(PasswordChangeRequiredError):
        authenticate.execute(token)
    assert authenticate.execute(token, allow_pending_password_change=True).user.id == user.id


def test_usuario_desativado_perde_a_sessao(issuer):
    user = _user()
    repo = _FakeRepository([user])
    token = issuer.issue(user)
    repo.users[user.id] = replace(user, is_active=False)

    with pytest.raises(InvalidClientTokenError):
        AuthenticateClientUseCase(repo, issuer).execute(token)


def test_troca_de_senha_exige_senha_atual_e_politica(issuer):
    user = _user()
    use_case = ChangePasswordUseCase(_FakeRepository([user]), issuer)

    with pytest.raises(WrongCurrentPasswordError):
        use_case.execute(user, "errada123", "NovaSenha2026")
    with pytest.raises(WeakPasswordError):
        use_case.execute(user, PASSWORD, "fraca")


# --- esqueci a senha -------------------------------------------------------------


def test_esqueci_a_senha_envia_link_e_redefine_uma_unica_vez():
    user = _user()
    repo = _FakeRepository([user])
    sender = _FakeEmailSender()

    RequestPasswordResetUseCase(repo, sender, "https://interasisai.com.br/", clock=lambda: NOW).execute(user.email)

    assert len(sender.sent) == 1
    body = sender.sent[0][2]
    token = body.split("token=")[1].split()[0]
    assert "https://interasisai.com.br/pt-BR/portal/redefinir-senha?token=" in body
    assert hash_reset_token(token) in repo.reset_tokens

    reset = ResetPasswordUseCase(repo, clock=lambda: NOW + timedelta(minutes=30))
    reset.execute(token, "NovaSenha2026")
    assert verify_password("NovaSenha2026", repo.users[user.id].password_hash)

    with pytest.raises(InvalidResetTokenError):
        reset.execute(token, "OutraSenha2026")


def test_link_de_redefinicao_expira_em_uma_hora():
    user = _user()
    repo = _FakeRepository([user])
    sender = _FakeEmailSender()
    RequestPasswordResetUseCase(repo, sender, "https://x.com", clock=lambda: NOW).execute(user.email)
    token = sender.sent[0][2].split("token=")[1].split()[0]

    with pytest.raises(InvalidResetTokenError):
        ResetPasswordUseCase(repo, clock=lambda: NOW + timedelta(hours=1, seconds=1)).execute(token, "NovaSenha2026")


def test_esqueci_a_senha_nao_envia_para_email_desconhecido_ou_inativo():
    sender = _FakeEmailSender()
    repo = _FakeRepository([_user(is_active=False)])
    use_case = RequestPasswordResetUseCase(repo, sender, "https://x.com", clock=lambda: NOW)

    use_case.execute("ninguem@x.com")
    use_case.execute("dono@clinica.com")

    assert sender.sent == []
