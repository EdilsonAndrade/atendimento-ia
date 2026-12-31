import os
import threading
from datetime import datetime
from typing import Dict, Any, List, Optional
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
import google_auth_httplib2
import httplib2
from util.time_helpers import ensure_business_timezone
from modules.observability.interface.logger_factory import get_logger

def _evento_bloqueia_horario(evento: Dict[str, Any]) -> bool:
    """True se o evento ocupa de fato a agenda no período consultado."""
    if evento.get("status") == "cancelled":
        return False
    if evento.get("transparency") == "transparent":
        return False
    if evento.get("eventType") in ("workingLocation", "birthday"):
        return False
    for participante in evento.get("attendees") or []:
        if participante.get("self") and participante.get("responseStatus") == "declined":
            return False
    return True


class GoogleCalendarService:
    def __init__(self, service_account_path: str = "credentials.json"):
        # Escopo necessário para ler e escrever na agenda do Google
        self.scopes = ['https://www.googleapis.com/auth/calendar']
        
        # Carrega a chave da Service Account
        if not os.path.exists(service_account_path):
            raise FileNotFoundError(f"Arquivo de credenciais não encontrado em: {service_account_path}")
            
        self.credentials = Credentials.from_service_account_file(
            service_account_path, 
            scopes=self.scopes
        )
        print(
            " -> [GOOGLE CALENDAR] "
            f"service_account={self.credentials.service_account_email!r} "
            f"credentials_file={os.path.abspath(service_account_path)!r}"
        )
        # O cliente do googleapiclient (httplib2) NÃO é thread-safe. O /api/v1/chat roda
        # cada conversa em asyncio.to_thread, então várias conversas simultâneas usavam
        # o MESMO objeto de conexão em paralelo — sob carga isso gera erros intermitentes
        # (SSL/IncompleteRead/respostas trocadas) que a tool converte em "Não foi possível
        # concluir o agendamento agora". Agora cada thread tem o próprio cliente, com
        # timeout de rede para uma chamada travada não segurar a conversa até o 504.
        self._local = threading.local()
        self.http_timeout_seconds = float(os.getenv("GOOGLE_CALENDAR_HTTP_TIMEOUT", "15"))

    @property
    def service(self):
        service = getattr(self._local, "service", None)
        if service is None:
            http = google_auth_httplib2.AuthorizedHttp(
                self.credentials, http=httplib2.Http(timeout=self.http_timeout_seconds)
            )
            service = build('calendar', 'v3', http=http, cache_discovery=False)
            self._local.service = service
        return service

    def check_availability(
        self,
        calendar_id: str,
        start_time: datetime,
        end_time: datetime,
        tenant_id: str = "unknown",
        thread_id: str = "unknown",
    ) -> bool:
        """
        Verifica se há conflitos de horários na agenda do tenant.
        """
        start_iso = ensure_business_timezone(start_time)
        end_iso = ensure_business_timezone(end_time)

        try:
            events_result = self.service.events().list(
                calendarId=calendar_id,
                timeMin=start_iso,
                timeMax=end_iso,
                singleEvents=True
            ).execute()
        except Exception as e:
            get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="google_calendar_api").error(
                message=f"Google Calendar API error on events.list: {e}",
                method="modules.google_calendar.google_calendar_service.check_availability",
                line=36,
                thread_id=thread_id,
                extra={"calendar_id": calendar_id, "error": str(e)},
            )
            raise

        events = events_result.get('items', [])
        # Só conta como conflito o evento que realmente BLOQUEIA o horário. Antes qualquer
        # item da lista ocupava a agenda — inclusive eventos marcados como "Disponível"
        # (transparency=transparent: o padrão do Google para eventos de dia inteiro,
        # feriados, lembretes), "local de trabalho" e convites recusados —, e a IA dizia
        # "horário ocupado" para horários livres. Evento de dia inteiro marcado como
        # "Ocupado" (ex.: férias) continua bloqueando.
        return not any(_evento_bloqueia_horario(ev) for ev in events)

    def create_event(
        self,
        calendar_id: str,
        summary: str,
        start_time: datetime,
        end_time: datetime,
        description: str = "",
        tenant_id: str = "unknown",
        thread_id: str = "unknown",
        private_properties: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Insere o agendamento no Google Calendar do cliente/tenant.
        `private_properties` vai em `extendedProperties.private` (ex.: e-mail do
        cliente final, usado depois para enviar o cancelamento do convite — spec 020).
        """
        start_iso = ensure_business_timezone(start_time)
        end_iso = ensure_business_timezone(end_time)

        event_body = {
            'summary': summary,
            'description': description,
            'start': {
                'dateTime': start_iso,
                'timeZone': 'America/Sao_Paulo',
            },
            'end': {
                'dateTime': end_iso,
                'timeZone': 'America/Sao_Paulo',
            },
        }
        if private_properties:
            event_body['extendedProperties'] = {
                'private': {k: str(v) for k, v in private_properties.items() if v is not None}
            }

        try:
            event = self.service.events().insert(
                calendarId=calendar_id,
                body=event_body
            ).execute()
        except Exception as e:
            get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="google_calendar_api").error(
                message=f"Google Calendar API error on events.insert: {e}",
                method="modules.google_calendar.google_calendar_service.create_event",
                line=74,
                thread_id=thread_id,
                extra={"calendar_id": calendar_id, "error": str(e)},
            )
            raise

        return {
            "status": "created",
            "event_id": event.get("id"),
            "link": event.get("htmlLink")
        }

    def list_events(
        self,
        calendar_id: str,
        start_time: datetime,
        end_time: datetime,
        query: Optional[str] = None,
        tenant_id: str = "unknown",
        thread_id: str = "unknown",
    ) -> List[Dict[str, Any]]:
        """
        Lista/busca eventos em um intervalo de tempo para consultar ou localizar o event_id.
        Permite filtrar pelo nome do cliente usando o parâmetro `query` (q).
        """
        start_iso = ensure_business_timezone(start_time)
        end_iso = ensure_business_timezone(end_time)

        params = {
            "calendarId": calendar_id,
            "timeMin": start_iso,
            "timeMax": end_iso,
            "singleEvents": True,
            "orderBy": "startTime"
        }

        # Filtra por texto se passado (ex: nome do cliente)
        if query:
            params["q"] = query

        items = []
        try:
            # Pagina: agendas cheias passam de 250 eventos na janela (EDI-141).
            while True:
                events_result = self.service.events().list(**params).execute()
                items.extend(events_result.get('items', []))
                page_token = events_result.get('nextPageToken')
                if not page_token:
                    break
                params["pageToken"] = page_token
        except Exception as e:
            get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="google_calendar_api").error(
                message=f"Google Calendar API error on events.list: {e}",
                method="modules.google_calendar.google_calendar_service.list_events",
                line=111,
                thread_id=thread_id,
                extra={"calendar_id": calendar_id, "has_query_filter": bool(query), "error": str(e)},
            )
            raise

        result = []
        for item in items:
            result.append({
                "event_id": item.get("id"),
                "summary": item.get("summary", ""),
                "description": item.get("description", ""),
                "start": item.get("start", {}).get("dateTime") or item.get("start", {}).get("date"),
                "end": item.get("end", {}).get("dateTime") or item.get("end", {}).get("date"),
                "private": (item.get("extendedProperties") or {}).get("private") or {},
                "blocks_time": _evento_bloqueia_horario(item),
                "created": item.get("created"),
            })

        return result

    def get_event(
        self,
        calendar_id: str,
        event_id: str,
        tenant_id: str = "unknown",
        thread_id: str = "unknown",
    ) -> Optional[Dict[str, Any]]:
        """
        Busca um evento (início, fim, título e `extendedProperties.private`).
        Retorna None em erro — usado só para enriquecer o cancelamento (spec 020).
        """
        try:
            item = self.service.events().get(calendarId=calendar_id, eventId=event_id).execute()
        except Exception as e:
            get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="google_calendar_api").error(
                message=f"Google Calendar API error on events.get: {e}",
                method="modules.google_calendar.google_calendar_service.get_event",
                line=175,
                thread_id=thread_id,
                extra={"calendar_id": calendar_id, "event_id": event_id, "error": str(e)},
            )
            return None

        return {
            "event_id": item.get("id"),
            "summary": item.get("summary", ""),
            "description": item.get("description", ""),
            "start": item.get("start", {}).get("dateTime") or item.get("start", {}).get("date"),
            "end": item.get("end", {}).get("dateTime") or item.get("end", {}).get("date"),
            "private": (item.get("extendedProperties") or {}).get("private") or {},
        }

    def delete_event(
        self,
        calendar_id: str,
        event_id: str,
        tenant_id: str = "unknown",
        thread_id: str = "unknown",
    ) -> Dict[str, Any]:
        """
        Deleta um evento específico do Google Calendar do cliente/tenant.
        """
        try:
            self.service.events().delete(
                calendarId=calendar_id,
                eventId=event_id
            ).execute()
            return {"status": "deleted", "event_id": event_id}
        except Exception as e:
            get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="google_calendar_api").error(
                message=f"Google Calendar API error on events.delete: {e}",
                method="modules.google_calendar.google_calendar_service.delete_event",
                line=131,
                thread_id=thread_id,
                extra={"calendar_id": calendar_id, "event_id": event_id, "error": str(e)},
            )
            return {"status": "error", "message": str(e)}