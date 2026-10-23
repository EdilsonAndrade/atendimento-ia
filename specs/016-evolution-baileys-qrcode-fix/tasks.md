# Tasks: Evolution API — corrigir pareamento do WhatsApp via QR Code

**Input**: `/specs/016-evolution-baileys-qrcode-fix/` (spec.md, plan.md, research.md, quickstart.md)
**Tests**: Sem testes unitários (mudança só de infraestrutura); validação manual via quickstart.md.

## Phase 1: Setup

- [x] T001 Confirmar versão em execução (`2.3.7` / Baileys `7.0.0-rc.9`) — confirmado pelo usuário
- [x] T002 Fixar SHA do fork `doryani-ai/Baileys#fix/companion-reg-refresh` → `4f263f0e365c2e74dd1b824031d1c5910f518c26` e conferir alvo do patch em `src/Socket/messages-recv.ts`

## Phase 2: US1 — Conectar número novo via QR (P1)

- [x] T003 [US1] Criar `infrastructure/evolution-api/Dockerfile` (v2.3.7 + Baileys fork + guard pairing code + verificação no build)
- [x] T004 [US1] Criar `.github/workflows/evolution-api.yml` (build arm64 → GHCR `v2.3.7-baileys-crr` + deploy SSH só do `evolution-api`)

## Phase 3: US3 — Versão reproduzível (P2)

- [x] T005 [P] [US3] `docker-compose.yml`: trocar `evoapicloud/evolution-api:latest` por `ghcr.io/edilsonandrade/evolution-api:v2.3.7-baileys-crr`
- [x] T006 [P] [US3] `docker-compose-local.yml`: `build: ./infrastructure/evolution-api`

## Phase 4: Validação (pendente pelo usuário — regra do projeto: agente não sobe containers)

- [ ] T007 [US1] Quickstart local passos 1–6
- [ ] T008 [US2] Produção: atualizar compose da VM, rodar workflow, conferir sessões antigas `open`
- [ ] T009 Frontend: confirmar polling do QR (plan.md > Impacto no frontend)
