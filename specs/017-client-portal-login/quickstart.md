# Quickstart / Test Guide: Portal do cliente (Fase 1)

## 0. Configuração

`.env` do **agendamento-ia**:

```bash
CLIENT_JWT_SECRET=<python -c "import secrets; print(secrets.token_urlsafe(48))">
ADMIN_API_KEY=<outro valor aleatório>
CLIENT_PORTAL_URL=http://localhost:3001   # local; produção: https://interasisai.com.br
```

`.env` do **interasisai-web**: `ADMIN_API_KEY=<mesmo valor do backend>`.

Aplicar a migration: `alembic upgrade head` (ou subir o container, que aplica no start).

## 1. Testes automatizados

```bash
# backend
pytest tests/unit/test_client_portal_auth.py tests/unit/test_client_portal_admin_and_whatsapp.py -v
# front (na pasta interasisai-web)
npx jest src/app/api/portal src/app/api/admin/tenants src/components/portal src/components/admin/tenants/TenantUsersCard.test.tsx src/i18n/locales/__tests__/portal-parity.test.ts
```

## 2. Admin cria o acesso

1. Acesse `/pt-BR/admin/tenants`, abra um tenant ativo.
2. No card **Acesso ao portal do cliente**, informe nome + e-mail e clique em **Criar acesso**.
3. Copie a senha temporária (aparece uma única vez).
4. Conferir no banco:
   ```sql
   SELECT email, tenant_id, must_change_password, is_active FROM tenant_users ORDER BY created_at DESC;
   ```

## 3. Cliente entra

1. Em aba anônima, acesse `/pt-BR/portal`, entre com o e-mail e a senha temporária.
2. Tela **Crie sua senha** → trocar (mín. 8, letras e números).
3. Aparece o menu **Conectar WhatsApp** e o card **WhatsApp Oficial — Em breve**.
4. Bloqueio: errar a senha 5x → "Muitas tentativas" (15 min).

## 4. Conectar WhatsApp

1. Clique em **Gerar QR Code** e escaneie pelo WhatsApp (Aparelhos conectados).
2. O QR se atualiza sozinho; após ler, a tela mostra **Conectado** + número.
3. Conferir a instância do tenant:
   ```sql
   SELECT tenant_id, instance_name FROM whatsapp_instances WHERE tenant_id = '<TENANT_ID>';
   ```
4. **Desconectar** → confirmar → volta para "Desconectado".

## 5. Revogação e segurança

1. No admin, desmarque **Ativo** do usuário → no portal, a próxima ação volta ao login ("Sua sessão expirou").
2. Rotas admin sem chave devem falhar:
   ```bash
   curl -i http://localhost:8001/api/v1/tenants/<TENANT_ID>/users            # 401
   curl -i -H "X-Admin-Key: $ADMIN_API_KEY" http://localhost:8001/api/v1/tenants/<TENANT_ID>/users   # 200
   ```
3. Token do widget não abre o portal:
   ```bash
   curl -i -H "Authorization: Bearer <token do /api/v1/chat/init>" http://localhost:8001/api/v1/client/whatsapp-qr/status   # 401
   ```

## 6. Esqueci a senha

1. `/pt-BR/portal/esqueci-senha` → informe o e-mail → chega o link (SMTP do EDI-63).
2. Abra o link → crie a nova senha → entre. O mesmo link usado de novo dá "link inválido".
