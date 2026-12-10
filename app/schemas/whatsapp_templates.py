"""Schemas dos templates do WhatsApp Oficial (EDI-140)."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from modules.whatsapp_templates.domain.template import (
    MessageTemplate,
    NewTemplate,
    TemplateButton,
    TemplateSuggestion,
)


class TemplateButtonSchema(BaseModel):
    type: Literal["QUICK_REPLY"] = "QUICK_REPLY"
    text: str = Field(..., max_length=100)


class TemplateCreateRequest(BaseModel):
    name: str = Field(..., max_length=512, examples=["confirmacao_consulta"])
    language: str = Field(default="pt_BR", max_length=10)
    category: Literal["UTILITY", "MARKETING"] = "UTILITY"
    body: str = Field(..., max_length=2000)
    examples: list[str] = Field(default_factory=list, max_length=20)
    buttons: list[TemplateButtonSchema] = Field(default_factory=list, max_length=10)

    def to_domain(self) -> NewTemplate:
        return NewTemplate(
            name=self.name,
            language=self.language,
            category=self.category,
            body=self.body,
            examples=tuple(self.examples),
            buttons=tuple(TemplateButton(text=button.text, type=button.type) for button in self.buttons),
        )


def _buttons(buttons: tuple[TemplateButton, ...]) -> list[dict]:
    return [{"type": button.type, "text": button.text} for button in buttons]


class TemplateResponse(BaseModel):
    name: str
    language: str
    category: str
    status: str
    body: str
    examples: list[str]
    buttons: list[dict]
    rejected_reason: str | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_template(cls, template: MessageTemplate) -> "TemplateResponse":
        return cls(
            name=template.name,
            language=template.language,
            category=template.category,
            status=template.status,
            body=template.body,
            examples=list(template.examples),
            buttons=_buttons(template.buttons),
            rejected_reason=template.rejected_reason,
            updated_at=template.updated_at,
        )


class TemplateListResponse(BaseModel):
    templates: list[TemplateResponse]
    synced: bool = Field(..., description="false quando a Meta não respondeu e a lista veio do cache local.")


class TemplateSuggestionResponse(BaseModel):
    key: str
    title: str
    name: str
    language: str
    category: str
    body: str
    examples: list[str]
    buttons: list[dict]

    @classmethod
    def from_suggestion(cls, suggestion: TemplateSuggestion) -> "TemplateSuggestionResponse":
        return cls(
            key=suggestion.key,
            title=suggestion.title,
            name=suggestion.name,
            language=suggestion.language,
            category=suggestion.category,
            body=suggestion.body,
            examples=list(suggestion.examples),
            buttons=_buttons(suggestion.buttons),
        )
