# Instância única do rate limiter (slowapi), isolada para quebrar a referência
# cíclica entre main.py e os endpoints.
#
# Em produção a API fica atrás do Nginx Proxy Manager (rede docker
# `simplificandoai_default`). Com `get_remote_address` puro, `request.client.host`
# é SEMPRE o IP do container do proxy — ou seja, o "10/minute" do /chat e o
# "5/minute" do /chat/init viravam um limite GLOBAL somado de todos os visitantes
# de todos os tenants. Bastavam alguns visitantes simultâneos para o widget começar
# a receber 429 ("dá pau" intermitente). A chave agora é o IP real do cliente,
# lido do X-Real-IP / X-Forwarded-For que o proxy repassa.
from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request


def get_client_ip(request: Request) -> str:
    """IP real do visitante. Prioriza X-Real-IP (o Nginx Proxy Manager grava o
    $remote_addr da conexão — o cliente não consegue forjar), depois o primeiro
    IP do X-Forwarded-For e, por último, o endereço da conexão TCP (acesso
    direto, sem proxy)."""
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip

    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        primeiro_ip = forwarded_for.split(",")[0].strip()
        if primeiro_ip:
            return primeiro_ip

    return get_remote_address(request)


limiter = Limiter(key_func=get_client_ip)
