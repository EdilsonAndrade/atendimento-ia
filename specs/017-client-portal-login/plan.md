# Implementation Plan: Portal do cliente (Fase 1)

**Branch**: `edilsonaandrade/edi-131-portal-do-cliente-fase-1-login-menu-conectar-whatsapp-qr` | **Date**: 2026-10-25 | **Spec**: [spec.md](./spec.md)

## Summary

Novo módulo `modules/client_portal` (domain/application/infrastructure, mesmo padrão de `modules/follow_up`) com autenticação de usuários do tenant, gestão pelo admin e conexão WhatsApp via Evolution. Front no `interasisai-web` (spec `031-portal-cliente`).

## Technical Context

**Language/Version**: Python 3.11, FastAPI, psycopg 3 (SQL puro), Alembic
**Dependencies novas**: nenhuma (`hashlib.scrypt`, `PyJWT` e `slowapi` já existem)
**Storage**: Postgres — `tenant_users`, `tenant_user_password_resets`
**Env novas**: `CLIENT_JWT_SECRET`, `CLIENT_JWT_EXPIRES_SECONDS` (default 28800), `ADMIN_API_KEY`, `CLIENT_PORTAL_URL` (default `https://interasisai.com.br`)

## Project Structure

```text
migrations/versions/0013_tenant_users.py
modules/client_portal/
  domain/passwords.py              # hash/verify scrypt, política, senha temporária
  domain/tenant_user.py            # entidade
  application/ports.py             # TenantUserRepository, ClientTokenIssuer, EmailSender, WhatsAppGateway
  application/auth.py              # login, me, troca, esqueci/redefinir senha
  application/user_admin.py        # CRUD de usuários pelo admin
  application/whatsapp_qr.py       # status / connect / qrcode / logout da instância do tenant
  infrastructure/postgres_tenant_user_repository.py
  infrastructure/postgres_tenant_instance_repository.py
  infrastructure/jwt_client_token.py
  infrastructure/evolution_gateway.py
app/core/admin_api_key.py           # dependência X-Admin-Key
app/core/client_auth.py             # dependência get_current_client
app/schemas/client_portal.py
app/api/v1/endpoints/client_auth.py
app/api/v1/endpoints/tenant_users.py
app/api/v1/endpoints/client_whatsapp_qr.py
tests/unit/test_client_portal_*.py
```

## Contrato

Ver EDI-131 (endpoints `/client-auth/*`, `/tenants/{tenant_id}/users*`, `/client/whatsapp-qr/*`). Ajuste: `GET /client/whatsapp-qr/status` também retorna `phone_number` e `profile_name` quando conectado.

## Segurança

- Segredo/`aud` do portal separados do JWT do widget (`SECRET_KEY`), senão um token público do widget abriria o portal.
- `token_version` no usuário: troca de senha/desativação/reset pelo admin incrementa e invalida tokens anteriores.
- Login: mesma resposta `401` para e-mail inexistente e senha errada; `403` (inativo) só após senha correta.
- Reset de senha: token aleatório de 32 bytes, guardado só o SHA-256, 1h, uso único.
