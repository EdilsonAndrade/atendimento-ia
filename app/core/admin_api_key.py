"""Proteção das rotas admin sensíveis do EDI-131 (gestão de usuários do portal).

As demais rotas admin do backend são chamadas direto pelo navegador e não têm
autenticação; estas devolvem senha temporária, então só aceitam requisições
com `X-Admin-Key` — enviada pelo servidor Next depois de validar a sessão
admin, nunca exposta ao navegador.
"""
import os
import secrets

from fastapi import Header, HTTPException, status


def verificar_admin_api_key(x_admin_key: str | None = Header(default=None)) -> None:
    expected = os.getenv("ADMIN_API_KEY", "")
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gestão de usuários indisponível: ADMIN_API_KEY não configurada.",
        )
    if not x_admin_key or not secrets.compare_digest(x_admin_key, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Chave de admin inválida.")
