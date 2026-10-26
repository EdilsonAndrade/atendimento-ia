"""Pedido de descadastro do lead (LGPD, EDI-134) — Domain layer.

Casamento da mensagem inteira (normalizada), nunca por trecho: "pode parar de
me lembrar amanhã?" não é opt-out. "não quero" sozinho também fica de fora —
costuma ser resposta a uma oferta, não pedido para sair.
"""
import re
import unicodedata

OPT_OUT_PHRASES = frozenset(
    {
        "sair",
        "parar",
        "pare",
        "stop",
        "descadastrar",
        "descadastre",
        "descadastrar meu numero",
        "me remova",
        "me remove",
        "me tire da lista",
        "nao quero mais",
        "nao quero mais receber",
        "nao quero receber",
        "nao quero receber mensagens",
        "nao quero mais receber mensagens",
        "nao me mande mais mensagens",
        "nao mande mais mensagens",
        "pare de mandar mensagens",
        "parar de receber",
        "cancelar inscricao",
    }
)


def normalize(text: str) -> str:
    without_accents = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    only_words = re.sub(r"[^a-z0-9 ]+", " ", without_accents.lower())
    return " ".join(only_words.split())


def is_opt_out_request(text: str) -> bool:
    return normalize(text) in OPT_OUT_PHRASES
