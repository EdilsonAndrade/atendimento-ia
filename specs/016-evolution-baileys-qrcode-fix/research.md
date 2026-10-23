# Research: 016 — pareamento QR Evolution

## Decisão 1: substituir o Baileys dentro da imagem v2.3.7

- **Decision**: `npm install baileys@github:doryani-ai/Baileys#4f263f0e…` sobre `evoapicloud/evolution-api:v2.3.7`.
- **Rationale**: Causa raiz é upstream ([Baileys #2737](https://github.com/WhiskeySockets/Baileys/issues/2737)); nenhuma release (Baileys rc13/rc14/master, Evolution 2.3.7/2.4.0-rc2) contém o handler. Receita validada pela comunidade em [evolution-api #2437](https://github.com/evolution-foundation/evolution-api/issues/2437) (comentário de 2026-09-10). Bônus: rc14 corrige CVE-2026-48063 (afeta < rc12).
- **Fixado por SHA** (não pela branch) para build reproduzível e evitar mudanças não revisadas do fork.
- **Alternatives considered**:
  - `CONFIG_SESSION_PHONE_VERSION`: resolve "QR não aparece", não este erro pós-scan; variável removida na v2.3.1.
  - `2.4.0-rc*` / `:latest`: pré-release, sem a correção, com bugs (#2539).
  - Aguardar release oficial: bloqueia onboarding de tenants por tempo indefinido.

## Decisão 2: patch do pairing code

- **Decision**: aplicar o guard em `link_code_companion_reg` (Baileys PR #2602), com `grep` que falha o build se o `sed` não casar.
- **Rationale**: Projeto não usa pairing code, mas o crash `Invalid buffer` derrubaria o socket se a notificação chegar. Alvo conferido no fonte do commit fixado (`src/Socket/messages-recv.ts:1131`).

## Decisão 3: distribuição

- **Decision**: workflow próprio, build `linux/arm64` no runner self-hosted, push GHCR, deploy SSH recriando só `evolution-api`.
- **Rationale**: Mesmo padrão do `deploy.yml`; VM é ARM64; não reinicia a API.
