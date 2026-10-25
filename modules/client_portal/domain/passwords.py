"""Regras de senha do portal do cliente (EDI-131) — Domain layer.

Hash com `hashlib.scrypt` (stdlib) para não adicionar dependência nova. O
formato guardado carrega os parâmetros, então dá para endurecê-los no futuro
sem invalidar as senhas já salvas.
"""
import base64
import hashlib
import hmac
import secrets

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_KEY_BYTES = 32

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128


class WeakPasswordError(ValueError):
    pass


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    key = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_KEY_BYTES
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, n, r, p, salt_b64, key_b64 = stored_hash.split("$")
        if algorithm != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(key_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def validate_password_strength(password: str) -> None:
    """Mín. 8 caracteres com ao menos uma letra e um número (contrato do EDI-131)."""
    if len(password) < MIN_PASSWORD_LENGTH or len(password) > MAX_PASSWORD_LENGTH:
        raise WeakPasswordError(
            f"A senha deve ter entre {MIN_PASSWORD_LENGTH} e {MAX_PASSWORD_LENGTH} caracteres."
        )
    if not any(char.isalpha() for char in password) or not any(char.isdigit() for char in password):
        raise WeakPasswordError("A senha deve conter ao menos uma letra e um número.")


def generate_temporary_password(length: int = 12) -> str:
    """Senha temporária que já cumpre a política (o cliente troca no 1º acesso).
    Sem caracteres ambíguos (0/O, 1/l/I), já que o admin repassa por mensagem."""
    letters = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"
    digits = "23456789"
    alphabet = letters + digits
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c in letters for c in candidate) and any(c in digits for c in candidate):
            return candidate


def generate_reset_token() -> str:
    return secrets.token_urlsafe(32)


def hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

