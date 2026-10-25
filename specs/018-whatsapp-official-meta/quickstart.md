# Quickstart / Test Guide: WhatsApp Oficial (EDI-133)

## 0. Configuração (uma vez)

`.env` da API (`/home/ubuntu/interasisai/atendimento-ia/.env`):

```bash
META_APP_ID=1457341063261698
META_APP_SECRET=<Meta for Developers > app InterasisAI > Configurações do app > Básico > Chave secreta>
META_EMBEDDED_SIGNUP_CONFIG_ID=2327483751320910
META_GRAPH_API_VERSION=v23.0
META_WEBHOOK_VERIFY_TOKEN=<valor livre, ex.: python3 -c "import secrets; print(secrets.token_urlsafe(32))">
TOKEN_ENCRYPTION_KEY=<python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())">
```

Recriar a API (`docker compose up -d --force-recreate chatatendimento-api`); a migration `0014_wa_official_conn` roda no start.

No app da Meta: **WhatsApp > Configuração > Webhook > Editar**
- URL de callback: `https://<dominio-da-api>/api/v1/webhook/whatsapp/meta`
- Token de verificação: o mesmo `META_WEBHOOK_VERIFY_TOKEN`
- Em **Campos do webhook**, assinar `messages`.

Teste da verificação:
```bash
curl "https://<dominio-da-api>/api/v1/webhook/whatsapp/meta?hub.mode=subscribe&hub.verify_token=<TOKEN>&hub.challenge=123"   # → 123
```

## 1. Testes automatizados

```bash
pytest tests/unit/test_whatsapp_official.py -v
# front (interasisai-web)
npx jest src/app/api/portal src/components/portal src/lib/metaEmbeddedSignup.test.ts src/i18n/locales/__tests__/portal-parity.test.ts
```

## 2. Conectar (como cliente)

Enquanto o App Review não sai, só quem tem papel no app (admin/desenvolvedor/testador) conclui a janela da Meta.

1. `/pt-BR/portal` → card **WhatsApp Oficial (Meta)**.
2. Escolha **O número que já uso no app WhatsApp Business** → **3. Conectar com a Meta** (libere pop-ups).
3. Na janela da Meta: entre no Facebook, selecione o portfólio, a WABA e o número; no celular, confirme a conexão no app WhatsApp Business (ele mostra o QR/aviso de coexistência).
4. A tela mostra **WhatsApp Oficial conectado!** com número, nome e qualidade.
5. Conferir:
   ```sql
   SELECT tenant_id, waba_id, phone_number_id, onboarding_type, status, display_phone_number, connected_at
   FROM tenant_whatsapp_connections;
   -- access_token_encrypted deve começar com "gAAAA" (Fernet), nunca o token puro
   ```

## 3. Atendimento

1. De outro celular, mande mensagem para o número oficial → a IA responde (aparece "digitando...").
2. Logs: `docker logs chatatendimento-api --since 5m 2>&1 | grep -i "meta"`.
3. Mensagem de teste: informe um número (só dígitos com DDI) → chega o template `hello_world` (em inglês).

## 4. Desconectar

1. **Desconectar WhatsApp Oficial** → confirmar → volta ao passo a passo.
2. `SELECT count(*) FROM tenant_whatsapp_connections WHERE tenant_id = '<TENANT_ID>';` → 0.
3. Coexistência: o app WhatsApp Business no celular continua funcionando.

## 5. Segurança

```bash
curl -i -X POST https://<dominio-da-api>/api/v1/webhook/whatsapp/meta -d '{}'      # 401 (sem assinatura)
curl -i https://<dominio-da-api>/api/v1/client/whatsapp-official/status             # 401 (sem login)
```
