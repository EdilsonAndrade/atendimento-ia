# Tasks: WhatsApp Oficial via Meta (EDI-133)

**Input**: `spec.md`, `quickstart.md` + front em `interasisai-web/specs/032-whatsapp-oficial/`

## Backend

- [x] T001 Migration `0014_wa_official_conn` (`tenant_whatsapp_connections`, token/PIN criptografados)
- [x] T002 Domínio `modules/whatsapp_official/domain/` (conexão, PIN, assinatura e parse do webhook)
- [x] T003 `application/official_connection.py` (status, connect, test, disconnect, resolve_inbound) + ports
- [x] T004 Infra: Graph API, Fernet, Postgres, config do app, `MetaCloudReplyChannel`
- [x] T005 `ReplyChannel` em `modules/webhook/whatsapp.py` (Evolution continua o padrão)
- [x] T006 Endpoints `/client/whatsapp-official/*` e webhook `GET|POST /webhook/whatsapp/meta`
- [x] T007 `.env.example` + `cryptography` no requirements
- [x] T008 `tests/unit/test_whatsapp_official.py` (16 testes; suíte unitária: 235 passando)

## Front

- [x] T009 Proxy: allowlist + `DELETE`; CSP liberando SDK/janela do Facebook
- [x] T010 `lib/metaEmbeddedSignup.ts` (SDK + FB.login com coexistência + postMessage)
- [x] T011 `useClientWhatsAppOfficial` + `PortalOfficialWhatsAppPanel` (passo a passo, teste, desconexão), i18n pt-BR/en/es
- [x] T012 Testes (32 passando nas suítes do portal)

## Pendente

- [ ] T013 Validação manual (quickstart.md) com a WABA do Edilson
- [ ] T014 App Review (vídeos) + seção WhatsApp/exclusão de dados na política de privacidade
- [ ] T015 Templates fora da janela de 24h — ticket separado
