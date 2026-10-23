# Implementation Plan: Evolution API — corrigir pareamento do WhatsApp via QR Code

**Branch**: `016-evolution-baileys-qrcode-fix` | **Date**: 2026-10-23 | **Spec**: [spec.md](./spec.md)

## Summary

Construir uma imagem própria da Evolution a partir de `evoapicloud/evolution-api:v2.3.7`, substituindo o Baileys `7.0.0-rc.9` pelo fork `doryani-ai/Baileys` (7.0.0-rc14, branch `fix/companion-reg-refresh`, commit `4f263f0`), que trata `companion_reg_refresh`. Publicar no GHCR (arm64) via workflow dedicado e trocar `:latest` nos compose pela imagem fixada. Sem mudança de código Python nem de contrato de API.

## Technical Context

**Language/Version**: Dockerfile / GitHub Actions (imagem base Node 24 Alpine da Evolution)
**Primary Dependencies**: Evolution API v2.3.7, Baileys fork 7.0.0-rc14
**Storage**: Sem mudança (Postgres `evolution` + Redis `evolution_redis` preservam sessões)
**Target Platform**: VM Oracle ARM64 (runner self-hosted), local Docker Desktop
**Constraints**: Sem migration/Alembic; sem prompt envolvido

## Project Structure

```text
infrastructure/evolution-api/Dockerfile      # NOVO: v2.3.7 + Baileys fork fixado por SHA
.github/workflows/evolution-api.yml          # NOVO: build arm64 → GHCR + deploy só do evolution-api
docker-compose.yml                           # image: ghcr.io/edilsonandrade/evolution-api:v2.3.7-baileys-crr
docker-compose-local.yml                     # build: ./infrastructure/evolution-api
```

**Structure Decision**: Workflow separado do `deploy.yml` (API) para só rebuildar/recriar a Evolution quando `infrastructure/evolution-api/**` mudar, sem tocar no container da API.

## Impacto no frontend (`interasisai-web`)

Nenhuma mudança de endpoint/contrato. Porém, com a correção, o QR é **re-renderizado** (mesmo ref, novo segredo) quando o WhatsApp manda `companion_reg_refresh` — e o QR do Baileys já rotaciona a cada ~20–60s. Logo, o QR devolvido no `POST /api/v1/whatsapp/instances` fica obsoleto rápido. O modal **deve** re-buscar o QR enquanto aberto:

- `GET /api/v1/whatsapp/instances/{instance_name}/qrcode` a cada **5s**
  - `200` `{"instance_name": "...", "qrcode_base64": "data:image/png;base64,..."}` → atualizar a imagem se mudou
  - `200` com `qrcode_base64: null` → instância conectada: parar polling e fechar/sinalizar sucesso
  - `400` `{"detail": "Instância já conectada ou não encontrada."}` → parar polling
- Parar o polling ao fechar o modal.

Se o front já faz isso, nada a mudar.

## Rollback

Voltar `image:` para `evoapicloud/evolution-api:v2.3.7` (nunca `:latest`) e `docker compose up -d --force-recreate evolution-api`.

## Saída / Revisão futura

Quando [Baileys #2765](https://github.com/WhiskeySockets/Baileys/pull/2765) for mergeado e a Evolution publicar release com ele: apagar `infrastructure/evolution-api/` e o workflow, e apontar para a tag oficial.
