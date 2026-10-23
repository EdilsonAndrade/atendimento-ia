# Feature Specification: Evolution API — corrigir pareamento do WhatsApp via QR Code

**Feature Branch**: `016-evolution-baileys-qrcode-fix`
**Created**: 2026-10-23
**Status**: Draft
**Input**: Sem ticket no Linear. "Não estou mais conseguindo cadastrar o telefone com o QR Code da Evolution API; no WhatsApp, ao escanear, aparece a mensagem 'não foi possível conectar'."

## Contexto / Causa raiz

- Desde ~2026-07-28 o WhatsApp envia `<notification type="companion_reg_refresh">` logo após o QR ser exibido, aposentando o *adv secret* embutido no QR. O Baileys (`7.0.0-rc.9`, fixado pela Evolution `v2.3.7`) apenas dá ack e descarta a notificação, então o QR exibido passa a carregar um segredo inválido → o celular mostra "não foi possível conectar o dispositivo" e `pair-success` nunca chega ([Baileys #2737](https://github.com/WhiskeySockets/Baileys/issues/2737)).
- Nenhuma release publicada do Baileys/Evolution tem a correção. Ela existe apenas no PR upstream [Baileys #2765](https://github.com/WhiskeySockets/Baileys/pull/2765) (aberto) / fork `doryani-ai/Baileys#fix/companion-reg-refresh` (7.0.0-rc14).
- Agravante: os compose usam `evoapicloud/evolution-api:latest`, que desde 2026-05-06 aponta para a pré-release `2.4.0-rc1` (ex.: bug #2539 `instance/connect` após `logout`).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Conectar um número novo via QR Code (Priority: P1)

O admin cria/abre a instância de um tenant, exibe o QR Code e o cliente escaneia pelo WhatsApp do celular. O aparelho deve ser vinculado e a instância ficar `open`.

**Why this priority**: Sem isso nenhum tenant novo consegue ser onboardado.

**Independent Test**: Criar instância nova, escanear o QR e verificar `connectionState = open` na Evolution.

**Acceptance Scenarios**:

1. **Given** a Evolution rodando com a imagem corrigida, **When** o QR é escaneado, **Then** o celular vincula o aparelho e `GET /instance/connectionState/{instance}` retorna `open`.
2. **Given** o servidor enviou `companion_reg_refresh` com o QR já na tela, **When** o QR é buscado novamente via `GET /api/v1/whatsapp/instances/{instance}/qrcode`, **Then** retorna o QR re-renderizado com o novo segredo, que é aceito pelo celular.

### User Story 2 - Sessões já conectadas continuam funcionando (Priority: P1)

**Acceptance Scenarios**:

1. **Given** instâncias já pareadas antes da troca de imagem, **When** o container `evolution-api` é recriado, **Then** as sessões seguem `open` e mensagens continuam chegando no webhook.

### User Story 3 - Versão da Evolution reproduzível (Priority: P2)

**Acceptance Scenarios**:

1. **Given** os arquivos compose, **When** a stack sobe, **Then** a Evolution usada é sempre `v2.3.7` + Baileys do commit fixado, nunca `:latest`/pré-release.

### Edge Cases

- Pareamento por *pairing code* (número): não usado pelo projeto, mas o patch opcional do fork (guard em `link_code_companion_reg`) é aplicado para evitar crash `Invalid buffer`.
- Build sem acesso ao GitHub: falha no build da imagem (não em runtime).

## Requirements *(mandatory)*

- **FR-001**: A Evolution DEVE rodar sobre `evoapicloud/evolution-api:v2.3.7` com Baileys substituído pelo fork com o handler de `companion_reg_refresh`, fixado por SHA de commit.
- **FR-002**: Os compose (`docker-compose.yml`, `docker-compose-local.yml`) NÃO DEVEM usar `:latest` para a Evolution.
- **FR-003**: A imagem DEVE ser buildada para `linux/arm64` (VM Oracle) e publicada no GHCR, com deploy automático quando os arquivos dela mudarem na `main`.
- **FR-004**: Nenhuma mudança de contrato nos endpoints do backend.

## Success Criteria *(mandatory)*

- **SC-001**: Novo número pareia via QR na primeira tentativa (ou após re-buscar o QR) e fica `open`.
- **SC-002**: Zero sessões existentes desconectadas pela troca.

## Assumptions

- Solução temporária até o PR #2765 ser mergeado e a Evolution publicar release com Baileys corrigido — revisar e voltar para a imagem oficial nesse momento.
- O frontend (`interasisai-web`, repo separado) re-busca o QR periodicamente enquanto o modal está aberto (ver plan.md > Impacto no frontend).
