"""Emissão/validação do JWT do portal do cliente (EDI-131) — Infrastructure layer.

Segredo (`CLIENT_JWT_SECRET`) e `aud` próprios, separados do JWT do widget de
chat (`SECRET_KEY`): o token do widget é público e também carrega `tenant_id`,
então dividir o segredo abriria o portal para qualquer visitante do site.
"""
import os
import time

import jwt

from modules.client_portal.application.ports import ClientTokenClaims, InvalidClientTokenError
from modules.client_portal.domain.tenant_user import TenantUser

AUDIENCE = "client_portal"
ALGORITHM = "HS256"
DEFAULT_EXPIRES_SECONDS = 8 * 60 * 60
MIN_SECRET_LENGTH = 32


class ClientTokenNotConfiguredError(Exception):
    pass


class JwtClientTokenIssuer:
    def __init__(self, secret: str | None = None, expires_in: int | None = None):
        self._secret = secret if secret is not None else os.getenv("CLIENT_JWT_SECRET", "")
        if len(self._secret) < MIN_SECRET_LENGTH:
            raise ClientTokenNotConfiguredError()
        self.expires_in = expires_in or int(
            os.getenv("CLIENT_JWT_EXPIRES_SECONDS", str(DEFAULT_EXPIRES_SECONDS))
        )

    def issue(self, user: TenantUser) -> str:
        now = int(time.time())
        payload = {
            "sub": user.id,
            "tenant_id": user.tenant_id,
            "ver": user.token_version,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + self.expires_in,
        }
        return jwt.encode(payload, self._secret, algorithm=ALGORITHM)

    def decode(self, token: str) -> ClientTokenClaims:
        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],
                audience=AUDIENCE,
                options={"require": ["sub", "tenant_id", "ver", "exp", "aud"]},
            )
        except jwt.InvalidTokenError as exc:
            raise InvalidClientTokenError() from exc
        return ClientTokenClaims(
            user_id=str(payload["sub"]),
            tenant_id=str(payload["tenant_id"]),
            token_version=int(payload["ver"]),
        )
