# Quickstart / Test Guide: 016 — pareamento QR Evolution

## Local

1. Build e subir só a Evolution:
   ```bash
   docker compose -f docker-compose-local.yml up -d --build evolution-api
   ```
2. Conferir versões dentro do container (esperado `"version": "2.3.7"` e Baileys `7.0.0-rc14`):
   ```bash
   docker exec evolution-api sh -c "grep '\"version\"' package.json; grep '\"version\"' node_modules/baileys/package.json"
   ```
3. Criar instância de teste e pegar o QR:
   ```bash
   curl -X POST http://localhost:8000/api/v1/whatsapp/instances \
     -H "Content-Type: application/json" \
     -d '{"tenant_id": "<TENANT_ID>", "instance_name": "teste_qr_016"}'
   ```
4. Abrir o painel → tela **Conectar WhatsApp** dessa instância → WhatsApp no celular → **Aparelhos conectados** > **Conectar um aparelho** → escanear.
   - Se o QR na tela for antigo, re-buscar: `curl http://localhost:8000/api/v1/whatsapp/instances/teste_qr_016/qrcode`
5. Validar estado `open`:
   ```bash
   curl http://localhost:8080/instance/connectionState/teste_qr_016 -H "apikey: $EVOLUTION_API_KEY"
   ```
6. Logs (não deve haver `Invalid buffer` nem loop de QR):
   ```bash
   docker logs -f evolution-api 2>&1 | grep -iE "companion|pair|qr|error"
   ```

## Produção

1. Na VM, em `/home/ubuntu/interasisai/docker-compose.yml`, trocar a imagem do `evolution-api` para `ghcr.io/edilsonandrade/evolution-api:v2.3.7-baileys-crr`.
2. Merge na `main` → workflow **Deploy para Oracle - Evolution API** builda, publica e recria só o `evolution-api` (ou rodar manualmente em Actions → *Run workflow*).
3. Repetir passos 2, 5 e 6 na VM; conferir que instâncias antigas seguem `open` e mensagens chegam no webhook.
4. Pareamento real: repetir passo 4 com o número do cliente.
