# Feature Specification: Templates de mensagem do WhatsApp Oficial (EDI-140)

**Feature Branch**: `edilsonaandrade/edi-140-templates-de-mensagem-do-whatsapp`
**Created**: 2026-12-09
**Status**: Draft
**Input**: Linear EDI-140 — templates do WhatsApp Oficial no portal e no admin; backend + telas.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Cliente cria um template a partir de um modelo sugerido e acompanha a aprovação (Priority: P1)

A empresa, com o WhatsApp Oficial conectado, abre a aba Templates no portal, escolhe um modelo sugerido (ex.: confirmação de consulta), ajusta o texto, preenche o exemplo de cada variável, mantém ou edita os botões de resposta rápida e envia para aprovação da Meta. Na lista, vê o template como "Em análise" e, depois, "Aprovado" ou "Rejeitado" com o motivo.

**Why this priority**: sem template aprovado nenhuma mensagem pode sair fora da janela de 24h; é a base da confirmação de agendamento (EDI-141).

**Independent Test**: criar um template no portal de um tenant conectado e ver o status mudar após a resposta da Meta.

**Acceptance Scenarios**:

1. **Given** o tenant tem WhatsApp Oficial conectado, **When** envia um template com variáveis, exemplos e até 3 botões, **Then** ele aparece na lista com status "Em análise".
2. **Given** um template em análise, **When** a Meta aprova ou rejeita, **Then** a lista mostra o novo status e, se rejeitado, o motivo.
3. **Given** um texto com `{{1}}` e `{{2}}`, **When** falta o exemplo de alguma variável, **Then** o envio é bloqueado com mensagem clara.
4. **Given** a Meta recusa o template na criação, **When** o cliente envia, **Then** vê a mensagem de erro da Meta e nada é salvo como pendente.
5. **Given** o tenant não tem WhatsApp Oficial conectado, **When** abre a aba, **Then** vê o aviso de que precisa conectar antes.

---

### User Story 2 - Admin monta os templates do tenant na implantação (Priority: P1)

O admin, no detalhe do tenant, lista, cria e apaga templates do mesmo jeito que o cliente, para entregar o tenant pronto.

**Why this priority**: na implantação quem configura é a InterasisAI.

**Independent Test**: pelo admin, criar e apagar um template de um tenant conectado.

**Acceptance Scenarios**:

1. **Given** um tenant conectado, **When** o admin cria um template, **Then** ele aparece na lista do admin e no portal do cliente.
2. **Given** um template existente, **When** o admin ou o cliente apaga, **Then** some das duas listas e da conta da Meta.

---

### User Story 3 - Sistema envia mensagem por template, inclusive fora da janela de 24h (Priority: P2)

Uma rotina interna (usada pelos próximos tickets) envia a um contato um template aprovado com os valores das variáveis. A mensagem enviada fica no histórico da conversa.

**Why this priority**: é o que os lembretes e confirmações vão usar; sem ela os templates não têm efeito.

**Independent Test**: disparar o envio de um template aprovado para um número de teste fora da janela de 24h e recebê-lo.

**Acceptance Scenarios**:

1. **Given** um template aprovado e cartão cadastrado na Meta, **When** o sistema envia com os parâmetros, **Then** o contato recebe o texto com as variáveis substituídas.
2. **Given** um template não aprovado ou inexistente, **When** o sistema tenta enviar, **Then** o envio é recusado com erro claro, sem chamada à Meta.

---

### User Story 4 - Clique em botão chega ao sistema e é respondido (Priority: P2)

O contato clica em "Confirmar" numa mensagem de template. O clique é registrado no histórico como mensagem do contato e, enquanto não houver um tratamento específico (EDI-141), a IA responde como se ele tivesse digitado o texto do botão.

**Why this priority**: sem isso o clique se perde e o contato fica sem resposta.

**Independent Test**: clicar num botão de uma mensagem de template recebida e ver o clique no histórico e a resposta da IA.

**Acceptance Scenarios**:

1. **Given** uma mensagem de template com botões, **When** o contato clica num botão, **Then** o texto do botão aparece no histórico como mensagem do contato e a IA responde.
2. **Given** um tratamento específico registrado para cliques (futuro EDI-141), **When** ele assume o clique, **Then** a IA não responde em duplicidade.

---

### Edge Cases

- Nome do template já existe na conta da Meta (mesmo nome e idioma): erro de duplicado com mensagem clara.
- Nome fora do padrão da Meta (só minúsculas, números e `_`): bloqueado antes do envio.
- Variáveis fora de sequência (`{{1}}` e `{{3}}` sem `{{2}}`): bloqueado.
- Mais de 3 botões de resposta rápida ou texto de botão acima de 25 caracteres: bloqueado.
- Template criado direto no Gerenciador da Meta: aparece na lista ao listar (sincroniza com a Meta).
- Meta pausa ou desativa um template por baixa qualidade: o status mostrado reflete isso.
- Token da conexão expirado/inválido ou Meta fora do ar: mensagem de erro, sem quebrar a tela.
- Webhook de status chega para um template desconhecido: é ignorado sem erro.
- Clique duplicado (Meta reentrega o evento): processado uma vez só.
- Tenant desconectado do WhatsApp Oficial: lista local fica, ações de criar/apagar ficam indisponíveis.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: O sistema DEVE listar os templates da conta WhatsApp Business do tenant, com nome, idioma, categoria, status (aprovado, em análise, rejeitado, pausado, desativado), corpo, botões e motivo da rejeição.
- **FR-002**: A listagem DEVE sincronizar com a Meta e manter uma cópia local com o status atual.
- **FR-003**: O cliente (portal) e o admin DEVEM poder criar template com nome, idioma, categoria (Utilidade ou Marketing), corpo com variáveis numeradas, exemplo obrigatório para cada variável e até 3 botões de resposta rápida.
- **FR-004**: O sistema DEVE validar nome, variáveis, exemplos e botões antes de enviar à Meta e devolver a mensagem de erro da Meta quando ela recusar.
- **FR-005**: O cliente e o admin DEVEM poder apagar um template pelo nome.
- **FR-006**: O sistema DEVE atualizar o status salvo quando a Meta avisar mudança de status de um template, guardando o motivo quando rejeitado.
- **FR-007**: O sistema DEVE oferecer uma rotina interna de envio de template para um contato, com nome, idioma e valores das variáveis, recusando templates não aprovados, e registrar a mensagem enviada no histórico.
- **FR-008**: O sistema DEVE receber cliques em botões de resposta rápida, registrá-los no histórico como mensagem do contato (uma vez só) e, se nenhum tratamento específico assumir o clique, encaminhar o texto do botão para a IA responder.
- **FR-009**: O sistema DEVE manter um catálogo de modelos sugeridos (confirmação de consulta, lembrete, oferta de antecipação), com texto, exemplos, categoria e botões, editável sem mudar código, que o portal e o admin usam para pré-preencher o formulário.
- **FR-010**: As ações de templates DEVEM exigir WhatsApp Oficial conectado; sem conexão, a tela explica o motivo.
- **FR-011**: O portal só DEVE acessar os templates do próprio tenant; o admin acessa qualquer tenant.
- **FR-012**: As telas DEVEM existir em pt-BR, en e es.

### Key Entities

- **Template de mensagem**: pertence a um tenant; nome, idioma, categoria, corpo, exemplos, botões, status, motivo da rejeição, id na Meta, datas.
- **Modelo sugerido**: chave, título, categoria, corpo, exemplos, botões, ordem, ativo.
- **Clique em botão**: mensagem do contato no histórico, com o texto do botão e referência à mensagem de template original.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Um cliente cria um template a partir de um modelo sugerido em menos de 2 minutos.
- **SC-002**: O status mostrado na lista reflete a decisão da Meta em até 1 minuto após o aviso dela.
- **SC-003**: 100% dos templates rejeitados mostram o motivo informado pela Meta.
- **SC-004**: 100% dos cliques em botão aparecem no histórico uma única vez e recebem resposta.
- **SC-005**: Uma mensagem de template aprovada é entregue a um contato fora da janela de 24h.

## Assumptions

- Só templates de texto (sem cabeçalho de mídia, rodapé, botões de link/telefone ou carrossel) nesta versão.
- Categoria Autenticação fica fora (não há caso de uso).
- O envio de template é usado por tickets seguintes (EDI-141/142); este ticket não agenda envios.
- A cobrança das mensagens de template é da Meta, no cartão da empresa; o sistema não controla esse custo.
- O campo de aviso de status de templates é assinado no app da Meta da InterasisAI (configuração manual no painel da Meta).
- Reaproveita a conexão oficial existente (EDI-133), o histórico de conversas e o fluxo de resposta da IA.
