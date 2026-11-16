"""Quem é o dono de um evento do Google Calendar (proteção entre clientes).

Bug reproduzido no chat do site em 16/11/2026: na conversa do cliente "QA Oito", a IA
consultou a agenda filtrando por texto ("QA Oito"), encontrou o evento de OUTRO cliente
("QA Oito B") e se ofereceu para cancelá-lo. `consultar_agenda` devolvia título e
event_id de qualquer evento do período e `cancelar_evento_google` apagava qualquer
event_id, sem conferir de quem era. A regra de privacidade estava só no prompt.

Agora a checagem é no código: só é "do cliente" o evento cujo e-mail/telefone gravado
bate com o e-mail/telefone que o próprio cliente informou nesta conversa (ou com o
número do WhatsApp de onde ele fala).
"""
import re
from typing import Any, Dict, Optional

_DIGITOS_MINIMOS_TELEFONE = 8
# Sequência com cara de telefone ("(19) 99999-0001", "+55 19 999990001"...). Cada número
# é comparado separadamente — juntar todos os dígitos do texto criaria coincidências
# falsas com datas e IDs.
_TELEFONE_NO_TEXTO_RE = re.compile(r"\+?\d[\d\s().-]{6,}\d")


def _digitos(valor: Optional[str]) -> str:
    return re.sub(r"\D", "", valor or "")


def telefone_do_canal(base_thread_id: Optional[str]) -> Optional[str]:
    """No WhatsApp o base_thread_id é '<tenant>:<telefone>' — esse número é verificado
    pelo próprio canal. No widget do site é '<tenant>:<uuid>' e não há telefone."""
    if not base_thread_id or ":" not in base_thread_id:
        return None
    sessao = base_thread_id.split(":", 1)[1]
    digitos = _digitos(sessao)
    if len(digitos) >= 10 and len(digitos) == len(sessao.lstrip("+")):
        return digitos
    return None


def identificadores_do_cliente(profile: Optional[Dict[str, Any]], base_thread_id: Optional[str] = None) -> Dict[str, Any]:
    profile = profile or {}
    email = (profile.get("email") or "").strip().lower() or None
    telefones = set()
    for tel in (profile.get("telefone"), telefone_do_canal(base_thread_id)):
        dig = _digitos(tel)
        if len(dig) >= _DIGITOS_MINIMOS_TELEFONE:
            telefones.add(dig[-_DIGITOS_MINIMOS_TELEFONE:])
    return {"email": email, "telefones": telefones}


def cliente_identificado(ids: Dict[str, Any]) -> bool:
    return bool(ids.get("email") or ids.get("telefones"))


def evento_pertence_ao_cliente(evento: Dict[str, Any], ids: Dict[str, Any]) -> bool:
    if not evento or not cliente_identificado(ids):
        return False

    privado = evento.get("private") or {}
    email_evento = (privado.get("cliente_email") or "").strip().lower()
    if ids.get("email") and email_evento and email_evento == ids["email"]:
        return True

    texto_evento = " ".join(
        str(v or "")
        for v in (
            evento.get("description"),
            evento.get("summary"),
            privado.get("cliente_telefone"),
            privado.get("cliente_email"),
        )
    )
    if ids.get("email") and ids["email"] in texto_evento.lower():
        return True
    telefones_evento = {
        _digitos(trecho)
        for trecho in _TELEFONE_NO_TEXTO_RE.findall(texto_evento)
        if len(_digitos(trecho)) >= _DIGITOS_MINIMOS_TELEFONE
    }
    return any(
        tel_evento.endswith(tel) for tel_evento in telefones_evento for tel in ids.get("telefones") or ()
    )
