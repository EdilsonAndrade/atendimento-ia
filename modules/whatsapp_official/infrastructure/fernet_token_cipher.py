"""Adapter Fernet de `TokenCipher` (EDI-133) — Infrastructure layer.

Gerar a chave: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Trocar a chave invalida os tokens salvos (o cliente precisa reconectar).
"""
import os

from cryptography.fernet import Fernet, InvalidToken


class TokenCipherNotConfiguredError(Exception):
    pass


class FernetTokenCipher:
    def __init__(self, key: str | None = None):
        key = key if key is not None else os.getenv("TOKEN_ENCRYPTION_KEY", "")
        try:
            self._fernet = Fernet(key.encode())
        except (ValueError, TypeError) as exc:
            raise TokenCipherNotConfiguredError(
                "TOKEN_ENCRYPTION_KEY ausente ou inválida (precisa ser uma chave Fernet)."
            ) from exc

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except InvalidToken as exc:
            raise TokenCipherNotConfiguredError("Não foi possível descriptografar o token (chave trocada?).") from exc
