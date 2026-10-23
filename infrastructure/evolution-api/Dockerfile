# Imagem da Evolution API com o Baileys corrigido para o pareamento via QR Code.
#
# COMENTÁRIO: Desde ~2026-07-28 o WhatsApp envia <notification type="companion_reg_refresh">
# após exibir o QR. O Baileys 7.0.0-rc.9 (fixado pela Evolution v2.3.7) descarta essa
# notificação e o celular responde "não foi possível conectar o dispositivo".
# A correção só existe no PR upstream WhiskeySockets/Baileys#2765 (ainda não mergeado),
# então trocamos o Baileys pelo fork que contém o handler, fixado por SHA de commit.
# REMOVER este Dockerfile e voltar para a imagem oficial quando a Evolution publicar
# uma release com o Baileys corrigido. Ver specs/016-evolution-baileys-qrcode-fix.
FROM evoapicloud/evolution-api:v2.3.7

ARG BAILEYS_REF=github:doryani-ai/Baileys#4f263f0e365c2e74dd1b824031d1c5910f518c26

WORKDIR /evolution

# COMENTÁRIO: Alpine não tem git; o npm precisa dele para clonar o fork, e o script
# `prepare` do pacote roda o tsc para gerar o lib/.
RUN apk add --no-cache git \
 && npm install --no-audit --no-fund "baileys@${BAILEYS_REF}" \
 && apk del git

# COMENTÁRIO: Guard do fluxo de pairing code (Baileys PR #2602): o WhatsApp envia
# link_code_companion_reg sem os campos de criptografia e o Baileys quebra com
# Boom('Invalid buffer', 400). O grep garante que o build falha se o sed não casar.
RUN sed -i "s|const linkCodeCompanionReg = getBinaryNodeChild(node, 'link_code_companion_reg');|&\n                if (!getBinaryNodeChildBuffer(linkCodeCompanionReg, 'primary_identity_pub')) { break; }|" \
      /evolution/node_modules/baileys/lib/Socket/messages-recv.js \
 && grep -q "primary_identity_pub')) { break; }" /evolution/node_modules/baileys/lib/Socket/messages-recv.js \
 && grep -rq "companion_reg_refresh" /evolution/node_modules/baileys/lib
