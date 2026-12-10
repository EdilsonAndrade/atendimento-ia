"""Um ciclo do robô de confirmação de presença (D1) — roda, processa, termina.

A API já roda o mesmo ciclo em loop (ver modules/presence_confirmation/composition.py).
Este script serve para forçar um ciclo na hora (teste) ou para agendar por cron.

Rodar com: python -m workers.presence_confirmation
"""
import asyncio
import json
import logging

from app.core.observability import init_observability, shutdown_observability, start_observability_flush
from modules.presence_confirmation.composition import run_cycle_once

logging.basicConfig(level=logging.INFO)


async def _main() -> None:
    init_observability()
    start_observability_flush()
    try:
        print(json.dumps(await asyncio.to_thread(run_cycle_once)))
    finally:
        await shutdown_observability()


if __name__ == "__main__":
    asyncio.run(_main())
