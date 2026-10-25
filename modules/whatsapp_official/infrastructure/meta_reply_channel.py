"""Canal de resposta da IA pela WhatsApp Cloud API (EDI-133) — Infrastructure layer.

Implementa o `ReplyChannel` de `modules/webhook/whatsapp.py`. O gateway é
síncrono (httpx), então roda em thread para não travar o event loop.
"""
import asyncio

from modules.whatsapp_official.application.ports import MetaGraphGateway


class MetaCloudReplyChannel:
    def __init__(self, gateway: MetaGraphGateway, phone_number_id: str, access_token: str, inbound_message_id: str):
        self._gateway = gateway
        self._phone_number_id = phone_number_id
        self._access_token = access_token
        self._inbound_message_id = inbound_message_id

    async def keep_typing(self, sender_phone: str, stop_event: asyncio.Event) -> None:
        # Um único "lida + digitando..." basta: a Meta mantém o indicador até a resposta (máx. ~25s).
        try:
            await asyncio.to_thread(
                self._gateway.mark_read_with_typing, self._phone_number_id, self._access_token, self._inbound_message_id
            )
        except Exception:
            pass
        await stop_event.wait()

    async def send_text(self, sender_phone: str, text: str) -> None:
        await asyncio.to_thread(self._gateway.send_text, self._phone_number_id, self._access_token, sender_phone, text)
