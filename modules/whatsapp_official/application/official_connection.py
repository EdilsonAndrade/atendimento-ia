"""Casos de uso do WhatsApp Oficial pelo portal do cliente (EDI-133) — Application layer.

`tenant_id` vem sempre do JWT do portal. O token da Meta só circula
descriptografado dentro do backend.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable, Protocol

from modules.whatsapp_official.application.ports import (
    MetaGraphGateway,
    MetaRequestError,
    MetaUnavailableError,
    OfficialConnectionRepository,
    TokenCipher,
)
from modules.whatsapp_official.domain.connection import (
    ONBOARDING_CLOUD_API,
    ONBOARDING_TYPES,
    STATUS_CONNECTED,
    STATUS_ERROR,
    OfficialConnection,
    generate_registration_pin,
)
from modules.whatsapp_templates.domain.template import (
    CATEGORY_UTILITY,
    MessageTemplate,
    body_variables,
    to_send_components,
)

# Modelo de exemplo da Meta: só sai dos números públicos de teste dela (erro 131058).
META_SAMPLE_TEMPLATE = "hello_world"


class AlreadyConnectedError(Exception):
    pass


class PhoneNumberInUseError(Exception):
    pass


class NotConnectedError(Exception):
    pass


class NoApprovedTemplateError(Exception):
    """O tenant não tem template aprovado para usar no envio de teste."""


class ApprovedTemplates(Protocol):
    def list_by_tenant(self, tenant_id: str) -> list[MessageTemplate]: ...


@dataclass(frozen=True)
class OfficialStatus:
    provider: str  # "evolution" | "meta_cloud"
    status: str  # "not_connected" | "connected" | "error"
    display_phone_number: str | None = None
    verified_name: str | None = None
    quality_rating: str | None = None
    connected_at: datetime | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class InboundTarget:
    """Para onde responder uma mensagem recebida no número oficial."""

    tenant_id: str
    phone_number_id: str
    access_token: str


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WhatsAppOfficialUseCase:
    def __init__(
        self,
        repository: OfficialConnectionRepository,
        gateway: MetaGraphGateway,
        cipher: TokenCipher,
        clock: Callable[[], datetime] = _utcnow,
        templates: ApprovedTemplates | None = None,
    ):
        self._repository = repository
        self._templates = templates
        self._gateway = gateway
        self._cipher = cipher
        self._clock = clock

    def status(self, tenant_id: str) -> OfficialStatus:
        connection = self._repository.get_by_tenant(tenant_id)
        if connection is None:
            return OfficialStatus(provider="evolution", status="not_connected")
        if not connection.is_connected:
            return OfficialStatus(provider="evolution", status=STATUS_ERROR, error_message=connection.error_message)

        # Qualidade muda com o tempo: consulta na hora, sem derrubar o status se a Meta falhar.
        quality_rating = None
        try:
            info = self._gateway.get_phone_number(connection.phone_number_id, self._token(connection))
            quality_rating = info.quality_rating
        except (MetaRequestError, MetaUnavailableError):
            pass
        return OfficialStatus(
            provider="meta_cloud",
            status=STATUS_CONNECTED,
            display_phone_number=connection.display_phone_number,
            verified_name=connection.verified_name,
            quality_rating=quality_rating,
            connected_at=connection.connected_at,
        )

    def connect(
        self, tenant_id: str, code: str, waba_id: str, phone_number_id: str, onboarding_type: str
    ) -> OfficialConnection:
        if onboarding_type not in ONBOARDING_TYPES:
            raise ValueError(f"onboarding_type inválido: {onboarding_type}")

        existing = self._repository.get_by_tenant(tenant_id)
        if existing is not None and existing.is_connected:
            raise AlreadyConnectedError()
        owner = self._repository.get_by_phone_number_id(phone_number_id)
        if owner is not None and owner.tenant_id != tenant_id:
            raise PhoneNumberInUseError()

        # MetaInvalidCodeError/MetaUnavailableError aqui: nada a salvar ainda.
        access_token = self._gateway.exchange_code(code)
        connection = OfficialConnection(
            tenant_id=tenant_id,
            waba_id=waba_id,
            phone_number_id=phone_number_id,
            onboarding_type=onboarding_type,
            status=STATUS_ERROR,
            access_token_encrypted=self._cipher.encrypt(access_token),
        )

        try:
            info = self._gateway.get_phone_number(phone_number_id, access_token)
            connection = replace(
                connection, display_phone_number=info.display_phone_number, verified_name=info.verified_name
            )
            # Coexistência: o número já está ativo no app WhatsApp Business — não registrar de novo.
            if onboarding_type == ONBOARDING_CLOUD_API:
                pin = generate_registration_pin()
                self._gateway.register_phone(phone_number_id, access_token, pin)
                connection = replace(connection, pin_encrypted=self._cipher.encrypt(pin))
            self._gateway.subscribe_app(waba_id, access_token)
        except (MetaRequestError, MetaUnavailableError) as exc:
            self._repository.save(replace(connection, error_message=str(exc)))
            raise

        connection = replace(connection, status=STATUS_CONNECTED, error_message=None, connected_at=self._clock())
        self._repository.save(connection)
        return connection

    def send_test_message(self, tenant_id: str, to: str) -> None:
        """Usa um template aprovado do próprio tenant, preenchido com os exemplos dele."""
        connection = self._connected(tenant_id)
        template = self._test_template(tenant_id)
        params = [
            template.examples[i] if i < len(template.examples) else "Teste"
            for i in range(len(body_variables(template.body)))
        ]
        self._gateway.send_template(
            connection.phone_number_id, self._token(connection), to, template.name, template.language,
            to_send_components(params),
        )

    def _test_template(self, tenant_id: str) -> MessageTemplate:
        templates = self._templates.list_by_tenant(tenant_id) if self._templates else []
        approved = [t for t in templates if t.is_approved and t.name != META_SAMPLE_TEMPLATE]
        if not approved:
            raise NoApprovedTemplateError()
        # Utilidade antes de marketing: mais barato e sem limite de marketing por pessoa.
        return min(approved, key=lambda t: t.category != CATEGORY_UTILITY)

    def disconnect(self, tenant_id: str) -> list[str]:
        """Remove a conexão local mesmo se a Meta falhar (o cliente sempre consegue
        sair/reconectar). Devolve as falhas da limpeza remota, para log."""
        connection = self._repository.get_by_tenant(tenant_id)
        if connection is None:
            raise NotConnectedError()

        failures: list[str] = []
        if connection.access_token_encrypted:
            access_token = self._token(connection)
            try:
                self._gateway.unsubscribe_app(connection.waba_id, access_token)
            except (MetaRequestError, MetaUnavailableError) as exc:
                failures.append(f"unsubscribe_app: {exc}")
            if connection.onboarding_type == ONBOARDING_CLOUD_API and connection.pin_encrypted:
                try:
                    self._gateway.deregister_phone(connection.phone_number_id, access_token)
                except (MetaRequestError, MetaUnavailableError) as exc:
                    failures.append(f"deregister_phone: {exc}")

        self._repository.delete(tenant_id)
        return failures

    def resolve_inbound(self, phone_number_id: str) -> InboundTarget | None:
        connection = self._repository.get_by_phone_number_id(phone_number_id)
        if connection is None or not connection.is_connected:
            return None
        return InboundTarget(
            tenant_id=connection.tenant_id,
            phone_number_id=connection.phone_number_id,
            access_token=self._token(connection),
        )

    def _connected(self, tenant_id: str) -> OfficialConnection:
        connection = self._repository.get_by_tenant(tenant_id)
        if connection is None or not connection.is_connected:
            raise NotConnectedError()
        return connection

    def _token(self, connection: OfficialConnection) -> str:
        return self._cipher.decrypt(connection.access_token_encrypted or "")
