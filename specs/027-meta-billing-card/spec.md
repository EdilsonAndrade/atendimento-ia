# Feature Specification: Facilitar o cadastro do cartão da Meta para quem usa o WhatsApp Oficial (EDI-161)

**Feature Branch**: `feat/EDI-161-cartao-meta-whatsapp`
**Created**: 2026-12-31
**Status**: Draft
**Input**: Linear EDI-161. Para iniciar conversas pelo WhatsApp Oficial, a conta do WhatsApp na Meta precisa ter um cartão. Hoje o portal mostra um aviso fixo, mesmo para quem já tem cartão, e abre uma tela geral da Meta, onde é fácil cadastrar no lugar errado. Se o envio falha por falta de pagamento, ninguém fica sabendo.

## Clarifications

### Session 2026-12-31

- Q: O que acontece com o lembrete de agendamento recusado por pagamento? → A: Sai por e-mail, se o contato tiver; sem e-mail, fica como não enviado. Quem não recebeu não é marcado como "não confirmou".
- Q: Quando o aviso de recusa some? → A: Quando a Meta entrega uma mensagem cobrada (modelo de mensagem) enviada depois da recusa.
- Q: De onde vêm as imagens do passo a passo? → A: Ilustrações simplificadas feitas nesta entrega, com textos em pt-BR, en e es, sem dados de clientes.
- Q: Existe endereço direto para a tela de cartão da conta do WhatsApp? → A: Sim, a tela de detalhes da conta tem endereço próprio (visto em 2026-12-31 numa conta real). Não é documentado pela Meta: a lista de contas continua como alternativa, com a etapa "Contas de mensagens", porque a lista abre em "Contas de anúncios".
- Q: (2027-01-01) A Meta não deixa a InterasisAI ler o cartão diretamente. Como mostrar a situação? → A: Só com sinais confiáveis. "Cadastrado" quando a Meta confirma ou quando uma mensagem cobrada foi entregue; "falta" só quando a Meta diz que falta; o resto é "não foi possível verificar".
- Q: (2027-01-01) Quais mensagens recusadas saem por e-mail? → A: Só lembretes de agendamento. Lista de espera, recuperação e retorno ficam de fora.
- Q: As telas reais podem aparecer nas ilustrações? → A: Só como referência. Cartão, empresa e identificação mostrados são fictícios.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ver se falta o cartão (Priority: P1)

O cliente abre a tela do WhatsApp Oficial e vê a situação real do cartão, em vez de um aviso igual para todos.

**Why this priority**: sem saber a situação real, o cliente ignora o aviso ou cadastra de novo sem precisar.

**Independent Test**: abrir a tela com uma conta com cartão, uma sem cartão e com a consulta à Meta indisponível.

**Acceptance Scenarios**:

1. **Given** que a Meta informa que falta a forma de pagamento, **When** o cliente abre a tela, **Then** vê "Falta cadastrar o cartão" e o botão para cadastrar.
2. **Given** um cliente com pagamento confirmado (pela Meta ou por mensagem cobrada entregue), **When** abre a tela, **Then** vê "Cartão cadastrado" e o aviso amarelo não aparece.
3. **Given** que a Meta não respondeu ou não deu informação suficiente, **When** a tela abre, **Then** aparece "Não foi possível verificar o cartão", sem afirmar que ele falta, com o botão e o passo a passo.

### User Story 2 - Ser avisado quando a mensagem não sai por pagamento (Priority: P1)

Quando a Meta recusa um envio por falta de pagamento, a mensagem deixa de constar como enviada, e o cliente e a equipe da InterasisAI veem um aviso.

**Why this priority**: hoje a falha é invisível e o cliente final fica sem lembrete.

**Independent Test**: simular a recusa por pagamento e conferir a mensagem, o portal e o admin.

**Acceptance Scenarios**:

1. **Given** um envio que constava como enviado, **When** chega a recusa por falta de pagamento, **Then** a mensagem deixa de constar como enviada e o portal e o admin mostram um aviso com a data da última recusa.
2. **Given** uma recusa por outro motivo (ex.: número inválido), **When** ela chega, **Then** nenhum aviso de pagamento aparece.
3. **Given** a mesma recusa entregue duas vezes, **When** a segunda chega, **Then** o resultado é o mesmo de uma só.
4. **Given** um lembrete recusado por pagamento e um contato com e-mail, **When** a recusa chega, **Then** o lembrete sai por e-mail uma única vez.
5. **Given** um lembrete recusado, um contato sem e-mail e nenhum outro pedido recebido, **When** o prazo de resposta termina, **Then** o agendamento não é marcado como "não confirmou".
6. **Given** um aviso de recusa em aberto, **When** a Meta entrega um modelo de mensagem cobrado, enviado depois da recusa, **Then** o aviso some do portal e do admin.
7. **Given** uma recusa da empresa A, **When** a empresa B abre a tela, **Then** B não vê nada sobre A.

### User Story 3 - Chegar ao lugar certo na Meta (Priority: P2)

O cliente sem cartão clica no botão e chega à conta do WhatsApp dele, não à conta de anúncios.

**Why this priority**: o cadastro no lugar errado é a causa principal das tentativas perdidas.

**Independent Test**: clicar no botão e conferir a tela aberta e a identificação mostrada no portal.

**Acceptance Scenarios**:

1. **Given** um cliente sem cartão, **When** clica no botão, **Then** a Meta abre na conta do WhatsApp dele.
2. **Given** que a Meta não abriu direto na conta, **When** o cliente volta ao portal, **Then** o passo a passo ensina o caminho pela lista de contas, com o nome e a identificação da conta a procurar.

### User Story 4 - Seguir o passo a passo (Priority: P2)

O cliente segue um passo a passo curto, com imagens, no idioma dele.

**Why this priority**: complementa o botão para quem não conhece a tela da Meta.

**Independent Test**: abrir o passo a passo em pt-BR, en e es.

**Acceptance Scenarios**:

1. **Given** um cliente sem cartão, **When** abre o passo a passo, **Then** vê as etapas com ilustrações e o alerta para não usar a conta de anúncios, em pt-BR, en e es.

### Edge Cases

- Tenant sem WhatsApp Oficial conectado: não há situação de cartão a mostrar.
- Tenant inexistente consultado no admin: não encontrado.
- Recusa de uma mensagem que o sistema não conhece (ex.: enviada antes desta entrega): o aviso aparece, sem alterar outra mensagem.
- Recusa de um número que não está conectado a nenhum tenant: ignorada.
- Aviso de entrega ou leitura fora de ordem não desfaz uma recusa.
- A conta tem cartão, mas a Meta recusou por pagamento (ex.: cartão vencido): o aviso de recusa aparece mesmo com "Cartão cadastrado".
- Uma mensagem gratuita entregue não prova pagamento e não apaga o aviso.
- A recusa chega depois do horário do agendamento ou depois que o contato já respondeu: nada sai por e-mail.
- O cliente troca de conta do WhatsApp: a recusa da conta antiga não vale para a nova.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: O sistema MUST mostrar uma de três situações: cartão cadastrado, falta cadastrar ou não foi possível verificar.
- **FR-002**: O sistema MUST só afirmar que o cartão falta quando a Meta informar isso; qualquer dúvida ou falha vira "não foi possível verificar".
- **FR-003**: O aviso amarelo MUST NOT aparecer para quem tem o cartão confirmado e nenhuma recusa em aberto.
- **FR-004**: O botão MUST levar à conta do WhatsApp do cliente; o passo a passo MUST ensinar também o caminho pela lista de contas.
- **FR-005**: O portal MUST mostrar o nome e a identificação da conta do WhatsApp a procurar.
- **FR-006**: O passo a passo MUST ter ilustrações sem dados de clientes, alerta sobre a conta de anúncios e versão em pt-BR, en e es.
- **FR-007**: O sistema MUST distinguir recusa por pagamento das recusas por outros motivos.
- **FR-008**: Uma mensagem recusada por pagamento MUST deixar de constar como enviada.
- **FR-009**: O portal e o admin MUST mostrar um aviso com a data da última recusa por pagamento.
- **FR-010**: O tratamento de uma recusa MUST ser idempotente.
- **FR-011**: Situação do cartão e recusas MUST ficar isoladas por tenant; portal exige login do cliente e admin exige credencial administrativa.
- **FR-012**: Um lembrete recusado por pagamento MUST sair por e-mail quando o contato tiver um; sem e-mail, fica como não enviado.
- **FR-013**: Quem não recebeu nenhum pedido MUST NOT ser marcado como "não confirmou".
- **FR-014**: O aviso de recusa MUST sumir só quando uma mensagem cobrada (modelo de mensagem) enviada depois da recusa for entregue.
- **FR-015**: O portal MUST NOT coletar nem guardar dados do cartão.

### Key Entities

- **Situação de pagamento**: situação do cartão, nome e identificação da conta, endereço para cadastrar e data da última recusa.
- **Mensagem enviada**: mensagem aceita pela Meta, ligada ao tenant e ao que a originou (ex.: lembrete), que pode virar recusada.
- **Recusa por pagamento**: tenant, conta, mensagem e data.

## Success Criteria *(mandatory)*

- **SC-001**: Nenhum cliente com cartão vê a afirmação de que o cartão falta.
- **SC-002**: O cliente sem cartão chega à tela da Meta com 1 clique a partir do portal.
- **SC-003**: 100% das recusas por pagamento recebidas aparecem no portal e no admin em até 1 minuto (na próxima abertura da tela).
- **SC-004**: Nenhuma mensagem recusada por pagamento consta como enviada.
- **SC-005**: A tela do WhatsApp Oficial continua utilizável quando a Meta está fora do ar.

## Out of Scope

- Cadastrar ou guardar o cartão no portal; pagar a Meta em nome do cliente.
- Textos de preço e planos do site (EDI-154).
- Avisos de falha por outros motivos, como número inválido.

## Assumptions

- Cada cliente paga a Meta com o próprio cartão, na própria conta do WhatsApp.
- A situação do cartão é consultada quando a tela abre, sem histórico.
- Alguns clientes com cartão verão "não foi possível verificar" até a primeira mensagem cobrada ser entregue. Um cartão removido pode só ser percebido na recusa seguinte.
- O aviso à empresa e à equipe aparece só nas telas; o e-mail citado acima é o lembrete ao contato final.
