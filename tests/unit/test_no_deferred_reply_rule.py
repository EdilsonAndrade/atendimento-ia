"""A IA não pode prometer resposta para depois ("só um instante que já te passo"):
o atendimento é pergunta → resposta, não existe segunda mensagem espontânea.
A regra vem de system_prompts (migration 0020_no_deferred_reply) com fallback local."""

import inspect

from modules.ia import agent_graph
from prompts import system_prompt_loader as loader


class _FakeRepo:
    def __init__(self, row=None, error=None):
        self._row = row
        self._error = error

    def get_by_key(self, prompt_key):
        assert prompt_key == "no_deferred_reply_rule"
        if self._error:
            raise self._error
        return self._row


def test_usa_o_texto_editado_no_admin(monkeypatch):
    monkeypatch.setattr(
        loader, "SystemPromptsRepository",
        lambda get_connection_func: _FakeRepo(row={"current_version": "regra editada no admin"}),
    )

    assert loader.carregar_no_deferred_reply_rule() == "regra editada no admin"


def test_cai_no_fallback_quando_o_banco_falha(monkeypatch):
    monkeypatch.setattr(
        loader, "SystemPromptsRepository",
        lambda get_connection_func: _FakeRepo(error=RuntimeError("connection refused")),
    )

    regra = loader.carregar_no_deferred_reply_rule()

    assert regra == loader._FALLBACK_NO_DEFERRED_REPLY_RULE
    assert "NEVER promise" in regra


def test_fallback_igual_ao_texto_da_migration():
    from importlib import import_module

    migration = import_module("migrations.versions.0020_no_deferred_reply")

    assert migration.NO_DEFERRED_REPLY_RULE == loader._FALLBACK_NO_DEFERRED_REPLY_RULE
    assert len(migration.revision) <= 32


def test_regra_entra_nos_tres_nos_de_resposta():
    for node in (agent_graph.institutional_node, agent_graph.operational_node, agent_graph.chitchat_node):
        assert "carregar_no_deferred_reply_rule()" in inspect.getsource(node), node.__name__
