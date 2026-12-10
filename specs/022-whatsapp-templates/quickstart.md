# Quickstart / Test Guide — EDI-140

1. Meta: app InterasisAI → WhatsApp → Configuração → Webhooks → assinar `message_template_status_update`.
2. Deploy do backend e `alembic upgrade head`; conferir:
   ```sql
   SELECT version_num FROM alembic_version;               -- 0021_whatsapp_templates
   SELECT key, title FROM whatsapp_template_suggestions ORDER BY sort_order;  -- 3 linhas
   ```
3. Portal de um tenant com WhatsApp Oficial conectado → painel **Templates** → "Usar modelo"
   "Confirmação de consulta" → enviar. Lista mostra "Em análise".
4. Aguardar a Meta (minutos): status vira "Aprovado" sozinho (webhook) ou ao recarregar (sincroniza).
5. Criar um template de Marketing com texto proibido para forçar rejeição → motivo aparece.
6. Admin → Tenants → detalhe → card **Templates do WhatsApp**: mesma lista; criar e apagar.
7. Envio fora da janela (com cartão na Meta) — via shell no container da API:
   ```python
   from modules.whatsapp_templates.composition import send_template_use_case
   send_template_use_case().execute("<tenant_id>", "55119...", "confirmacao_consulta", "pt_BR", ["Maria", "Dra. Ana", "12/01 às 14h"])
   ```
8. No celular, clicar "Confirmar" → a IA responde; no histórico:
   ```sql
   SELECT role, source, content, created_at FROM conversation_messages
   WHERE tenant_id = '<tenant_id>' ORDER BY created_at DESC LIMIT 5;  -- template + clique do lead + resposta
   ```
