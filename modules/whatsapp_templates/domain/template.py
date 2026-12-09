"""Templates de mensagem do WhatsApp Oficial (EDI-140) — Domain layer.

Só corpo de texto com variáveis numeradas (`{{1}}`, `{{2}}`…) e botões de resposta
rápida. Os limites seguem as regras da Meta para evitar uma ida à Graph API que
certamente seria recusada.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime

CATEGORY_UTILITY = "UTILITY"
CATEGORY_MARKETING = "MARKETING"
CATEGORIES = (CATEGORY_UTILITY, CATEGORY_MARKETING)

STATUS_APPROVED = "APPROVED"
STATUS_PENDING = "PENDING"
STATUS_REJECTED = "REJECTED"

BUTTON_QUICK_REPLY = "QUICK_REPLY"

NAME_PATTERN = re.compile(r"^[a-z0-9_]{1,512}$")
LANGUAGE_PATTERN = re.compile(r"^[a-z]{2,3}(_[A-Z]{2})?$")
VARIABLE_PATTERN = re.compile(r"\{\{\s*(\d+)\s*\}\}")
MAX_BODY_LENGTH = 1024
MAX_BUTTONS = 3
MAX_BUTTON_TEXT = 25


class InvalidTemplateError(ValueError):
    """Mensagem em pt-BR, pronta para a tela."""


@dataclass(frozen=True)
class TemplateButton:
    text: str
    type: str = BUTTON_QUICK_REPLY


@dataclass(frozen=True)
class NewTemplate:
    name: str
    language: str
    category: str
    body: str
    examples: tuple[str, ...] = ()
    buttons: tuple[TemplateButton, ...] = ()


@dataclass(frozen=True)
class MessageTemplate:
    tenant_id: str
    name: str
    language: str
    category: str
    status: str
    body: str
    examples: tuple[str, ...] = ()
    buttons: tuple[TemplateButton, ...] = ()
    meta_template_id: str | None = None
    rejected_reason: str | None = None
    updated_at: datetime | None = None

    @property
    def is_approved(self) -> bool:
        return self.status == STATUS_APPROVED


@dataclass(frozen=True)
class TemplateSuggestion:
    key: str
    title: str
    name: str
    language: str
    category: str
    body: str
    examples: tuple[str, ...] = ()
    buttons: tuple[TemplateButton, ...] = field(default_factory=tuple)


def body_variables(body: str) -> list[int]:
    """Números das variáveis na ordem em que aparecem (sem repetição)."""
    seen: list[int] = []
    for match in VARIABLE_PATTERN.finditer(body or ""):
        number = int(match.group(1))
        if number not in seen:
            seen.append(number)
    return seen


def normalize_reason(reason: str | None) -> str | None:
    """A Meta manda `NONE` quando não há motivo."""
    if not reason or reason.strip().upper() == "NONE":
        return None
    return reason.strip()


def validate_new_template(template: NewTemplate) -> NewTemplate:
    name = (template.name or "").strip()
    if not NAME_PATTERN.match(name):
        raise InvalidTemplateError("Nome inválido: use só letras minúsculas, números e _ (ex.: confirmacao_consulta).")
    if not LANGUAGE_PATTERN.match(template.language or ""):
        raise InvalidTemplateError("Idioma inválido (ex.: pt_BR, en_US, es).")
    if template.category not in CATEGORIES:
        raise InvalidTemplateError("Categoria inválida: use UTILITY ou MARKETING.")

    body = (template.body or "").strip()
    if not body:
        raise InvalidTemplateError("O texto da mensagem é obrigatório.")
    if len(body) > MAX_BODY_LENGTH:
        raise InvalidTemplateError(f"O texto pode ter no máximo {MAX_BODY_LENGTH} caracteres.")

    variables = body_variables(body)
    if sorted(variables) != list(range(1, len(variables) + 1)):
        raise InvalidTemplateError("As variáveis devem ser numeradas em sequência a partir de {{1}}.")
    if body.startswith("{{") or body.endswith("}}"):
        raise InvalidTemplateError("O texto não pode começar nem terminar com uma variável.")

    examples = tuple((example or "").strip() for example in template.examples)
    if len(examples) != len(variables) or any(not example for example in examples):
        raise InvalidTemplateError("Preencha um exemplo para cada variável.")

    buttons = tuple(TemplateButton(text=(button.text or "").strip(), type=button.type) for button in template.buttons)
    if len(buttons) > MAX_BUTTONS:
        raise InvalidTemplateError(f"Use no máximo {MAX_BUTTONS} botões.")
    for button in buttons:
        if button.type != BUTTON_QUICK_REPLY:
            raise InvalidTemplateError("Só botões de resposta rápida são aceitos.")
        if not button.text or len(button.text) > MAX_BUTTON_TEXT:
            raise InvalidTemplateError(f"Cada botão precisa de um texto de até {MAX_BUTTON_TEXT} caracteres.")
    if len({button.text.lower() for button in buttons}) != len(buttons):
        raise InvalidTemplateError("Os botões precisam ter textos diferentes.")

    return NewTemplate(
        name=name,
        language=template.language,
        category=template.category,
        body=body,
        examples=examples,
        buttons=buttons,
    )


# --- Formato da Graph API -------------------------------------------------------


def to_meta_components(template: NewTemplate) -> list[dict]:
    body: dict = {"type": "BODY", "text": template.body}
    if template.examples:
        body["example"] = {"body_text": [list(template.examples)]}
    components = [body]
    if template.buttons:
        components.append(
            {"type": "BUTTONS", "buttons": [{"type": button.type, "text": button.text} for button in template.buttons]}
        )
    return components


def from_meta(tenant_id: str, data: dict) -> MessageTemplate:
    """Template como a Graph API devolve em `GET /{waba_id}/message_templates`."""
    body, examples, buttons = "", (), ()
    for component in data.get("components") or []:
        kind = (component.get("type") or "").upper()
        if kind == "BODY":
            body = component.get("text") or ""
            rows = (component.get("example") or {}).get("body_text") or []
            examples = tuple(str(value) for value in (rows[0] if rows else []))
        elif kind == "BUTTONS":
            buttons = tuple(
                TemplateButton(text=button.get("text") or "", type=(button.get("type") or "").upper())
                for button in component.get("buttons") or []
            )
    return MessageTemplate(
        tenant_id=tenant_id,
        name=data.get("name") or "",
        language=data.get("language") or "",
        category=(data.get("category") or "").upper(),
        status=(data.get("status") or STATUS_PENDING).upper(),
        body=body,
        examples=examples,
        buttons=buttons,
        meta_template_id=str(data["id"]) if data.get("id") else None,
        rejected_reason=normalize_reason(data.get("rejected_reason")),
    )


def to_send_components(params: list[str], button_payloads: list[str] | None = None) -> list[dict]:
    components: list[dict] = []
    if params:
        components.append({"type": "body", "parameters": [{"type": "text", "text": str(value)} for value in params]})
    for index, payload in enumerate(button_payloads or []):
        if payload:
            components.append(
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": str(index),
                    "parameters": [{"type": "payload", "payload": payload}],
                }
            )
    return components


def render_body(body: str, params: list[str]) -> str:
    """Texto final enviado (para o histórico)."""
    def replace(match: re.Match) -> str:
        index = int(match.group(1)) - 1
        return str(params[index]) if 0 <= index < len(params) else match.group(0)

    return VARIABLE_PATTERN.sub(replace, body)
