# Quickstart / Test Guide: EDI-161

## Antes do código (T001 e T002)

**T001 — a Meta informa o cartão?** Na VM, no container da API. Só lê e não mostra token nem ids:

```bash
docker exec -i <container-da-api> python - <<'PY'
import httpx
from modules.whatsapp_official.infrastructure.fernet_token_cipher import FernetTokenCipher
from modules.whatsapp_official.infrastructure.meta_app_config import load_meta_app_config
from modules.whatsapp_official.infrastructure.postgres_official_connection_repository import PostgresOfficialConnectionRepository
c = PostgresOfficialConnectionRepository().get_by_tenant("<seu-tenant>")
h = {"Authorization": "Bearer " + FernetTokenCipher().decrypt(c.access_token_encrypted)}
base = f"https://graph.facebook.com/{load_meta_app_config().graph_api_version}/{c.waba_id}"
for f in ("primary_funding_id", "owner_business_info"):
    r = httpx.get(base, params={"fields": "id," + f}, headers=h, timeout=15)
    print(f, r.status_code, "presente" if r.json().get(f) else "ausente", (r.json().get("error") or {}).get("code"))
PY
```

Esperado: `primary_funding_id 200 presente None`.

**T002 — o endereço curto abre?** No navegador, logado na Meta, abrir com os seus números:

1. `https://business.facebook.com/latest/billing_hub/accounts/details/?asset_id=<conta>&business_id=<portfolio>`
2. `https://business.facebook.com/latest/billing_hub/accounts/details/?asset_id=<conta>`

## Testes automáticos

```bash
.venv/Scripts/python -m pytest tests/unit/test_whatsapp_billing.py tests/unit/test_whatsapp_official.py tests/unit/test_whatsapp_templates.py tests/unit/test_presence_confirmation.py tests/unit/test_results_panel.py tests/unit/test_alembic_revisions.py
.venv/Scripts/python -m pytest tests/integration/test_whatsapp_billing_api.py   # precisa do banco de desenvolvimento
# em interasisai-web
npm run lint && npx tsc --noEmit && npx jest --runInBand
```

## Na tela, depois de publicar

1. `alembic upgrade head`.
2. Portal → WhatsApp → WhatsApp Oficial: com cartão, aparece "Cartão cadastrado" e o aviso amarelo some.
3. Numa conta sem cartão: "Falta cadastrar o cartão", botão, nome e identificação, e passo a passo em pt-BR, en e es.
4. Admin → tenant: o card mostra a mesma situação.
5. Simular uma recusa em aberto (ambiente de teste):

```sql
INSERT INTO whatsapp_payment_failures (tenant_id, waba_id, failed_at)
SELECT tenant_id, waba_id, now() FROM tenant_whatsapp_connections WHERE tenant_id = '<tenant>';
```

6. Recarregar portal e admin: o aviso aparece com a data. Outro tenant não vê nada.
7. Desfazer: `DELETE FROM whatsapp_payment_failures WHERE tenant_id = '<tenant>' AND meta_message_id IS NULL;`
