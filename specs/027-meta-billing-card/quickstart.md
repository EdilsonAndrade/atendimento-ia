# Quickstart / Test Guide: EDI-161

## Antes do código

**T001 e T002**: feitos em 2027-01-01 (resultados em [research.md](research.md), R1 e R2).

**T032 — a Meta deixa ler o campo novo?** Na VM. Só lê e não mostra token:

```bash
docker exec -i <container-da-api> python - <<'PY'
import httpx, psycopg
from infrastructure.connection import DB_URI
from modules.whatsapp_official.infrastructure.fernet_token_cipher import FernetTokenCipher
from modules.whatsapp_official.infrastructure.meta_app_config import load_meta_app_config
v = load_meta_app_config().graph_api_version
f = "marketing_messages_onboarding_status"
with psycopg.connect(DB_URI, prepare_threshold=0) as conn:
    rows = conn.execute("SELECT tenant_id, waba_id, access_token_encrypted FROM tenant_whatsapp_connections WHERE access_token_encrypted IS NOT NULL").fetchall()
for tenant, waba, enc in rows:
    h = {"Authorization": "Bearer " + FernetTokenCipher().decrypt(enc)}
    r = httpx.get(f"https://graph.facebook.com/{v}/{waba}", params={"fields": "id," + f}, headers=h, timeout=15)
    d = r.json()
    print(tenant, r.status_code, d.get(f, "ausente"), (d.get("error") or {}).get("message"))
PY
```

Esperado: `200` com um valor, sem mensagem de erro.

## Testes automáticos

```bash
.venv/Scripts/python -m pytest tests/unit/test_whatsapp_billing.py tests/unit/test_whatsapp_official.py tests/unit/test_whatsapp_templates.py tests/unit/test_presence_confirmation.py tests/unit/test_results_panel.py tests/unit/test_alembic_revisions.py
.venv/Scripts/python -m pytest tests/integration/test_whatsapp_billing_api.py   # precisa do banco de desenvolvimento
# em interasisai-web
npm run lint && npx tsc --noEmit && npx jest --runInBand
```

## Na tela, depois de publicar

1. `alembic upgrade head`.
2. Portal → WhatsApp → WhatsApp Oficial: com cartão confirmado, aparece "Cartão cadastrado" e o aviso amarelo some.
3. Numa conta em que a Meta informa que falta pagamento: "Falta cadastrar o cartão", botão, nome e identificação, e passo a passo em pt-BR, en e es.
4. Admin → tenant: o card mostra a mesma situação.
5. Simular uma recusa em aberto (ambiente de teste):

```sql
INSERT INTO whatsapp_payment_failures (tenant_id, waba_id, failed_at)
SELECT tenant_id, waba_id, now() FROM tenant_whatsapp_connections WHERE tenant_id = '<tenant>';
```

6. Recarregar portal e admin: o aviso aparece com a data. Outro tenant não vê nada.
7. Desfazer: `DELETE FROM whatsapp_payment_failures WHERE tenant_id = '<tenant>' AND meta_message_id IS NULL;`
