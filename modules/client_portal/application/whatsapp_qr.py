"""Conexão do WhatsApp via QR (Evolution) pelo portal do cliente (EDI-131) — Application layer.

O tenant nunca informa o nome da instância: ela é sempre resolvida a partir do
`tenant_id` do token. Se o tenant ainda não tem instância, uma é criada com
nome derivado do `tenant_id`.
"""
import re
from dataclasses import dataclass

from modules.client_portal.application.ports import (
    TenantInstanceRepository,
    WhatsAppGateway,
    WhatsAppInstanceStatus,
)

NOT_CREATED = "not_created"
OPEN = "open"


@dataclass(frozen=True)
class QrCodeResult:
    instance_name: str | None
    state: str
    qrcode_base64: str | None


def derive_instance_name(tenant_id: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "_", tenant_id.lower()).strip("_-")
    return (slug or "tenant")[:90]


class WhatsAppQrUseCase:
    def __init__(self, instances: TenantInstanceRepository, gateway: WhatsAppGateway):
        self._instances = instances
        self._gateway = gateway

    def status(self, tenant_id: str) -> tuple[str | None, WhatsAppInstanceStatus]:
        instance_name = self._instances.get_instance_name(tenant_id)
        if instance_name is None:
            return None, WhatsAppInstanceStatus(state=NOT_CREATED)
        return instance_name, self._gateway.fetch_status(instance_name)

    def connect(self, tenant_id: str) -> QrCodeResult:
        instance_name = self._instances.get_instance_name(tenant_id)
        if instance_name is None:
            instance_name = self._new_instance_name(tenant_id)
            qrcode = self._gateway.create_instance(instance_name)
            self._instances.save(tenant_id, instance_name)
            return QrCodeResult(instance_name, "connecting", qrcode)

        status = self._gateway.fetch_status(instance_name)
        if status.state == OPEN:
            return QrCodeResult(instance_name, OPEN, None)
        if status.state == NOT_CREATED:
            # Cadastrada no banco, mas apagada na Evolution: recria com o mesmo nome.
            return QrCodeResult(instance_name, "connecting", self._gateway.create_instance(instance_name))
        return QrCodeResult(instance_name, "connecting", self._gateway.connect(instance_name))

    def qrcode(self, tenant_id: str) -> QrCodeResult:
        instance_name, status = self.status(tenant_id)
        if instance_name is None or status.state in (NOT_CREATED, OPEN):
            return QrCodeResult(instance_name, status.state, None)
        return QrCodeResult(instance_name, "connecting", self._gateway.connect(instance_name))

    def logout(self, tenant_id: str) -> bool:
        instance_name = self._instances.get_instance_name(tenant_id)
        if instance_name is None:
            return False
        self._gateway.logout(instance_name)
        return True

    def _new_instance_name(self, tenant_id: str) -> str:
        base = derive_instance_name(tenant_id)
        candidate = base
        suffix = 2
        while self._instances.instance_name_taken(candidate):
            candidate = f"{base}_{suffix}"
            suffix += 1
        return candidate
