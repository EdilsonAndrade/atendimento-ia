"""Mensagens retidas da conversa → mensagens do grafo (D1) — Application layer.

Depois do pedido de confirmação de presença entra também a marca de roteamento
OPERATIONAL (mesmo formato que o routing_agent grava): o "sim" do cliente é
continuação de um assunto de agenda e o roteador herda essa intenção como
"PREVIOUS TURN INTENT". A marca é filtrada do contexto enviado aos LLMs.
"""
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

PRESENCE_ROUTING_MARK = "Routing decision: OPERATIONAL"


def pending_to_graph_messages(messages) -> list[BaseMessage]:
    result: list[BaseMessage] = []
    for message in messages:
        if message.role == "human":
            result.append(HumanMessage(content=message.content))
            continue
        result.append(AIMessage(content=message.content))
        if message.source in ("presence", "recovery", "retorno"):
            result.append(AIMessage(content=PRESENCE_ROUTING_MARK))
    return result
