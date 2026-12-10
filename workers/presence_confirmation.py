"""Um ciclo do robô de confirmação de presença (D1) da fila de espera (D2) da recuperação de leads (D3) e do lembrete de retorno (D4) — roda, processa, termina.

A API já roda o mesmo ciclo em loop (ver modules/presence_confirmation/composition.py).
Este script serve para forçar um ciclo na hora (teste) ou para agendar por cron.

Rodar com: python -m workers.presence_confirmation
"""
import asyncio
import json
import logging

from app.core.observability import init_observability, shutdown_observability, start_observability_flush
from modules.presence_confirmation.composition import run_cycle_once
from modules.waitlist.composition import run_waitlist_cycle_once
from modules.lead_recovery.composition import run_recovery_cycle_once
from modules.return_reminder.composition import run_return_cycle_once

logging.basicConfig(level=logging.INFO)


async def _main() -> None:
    init_observability()
    start_observability_flush()
    try:
        print(json.dumps({
            "presence": await asyncio.to_thread(run_cycle_once),
            "waitlist": await asyncio.to_thread(run_waitlist_cycle_once),  # D2
            "recovery": await asyncio.to_thread(run_recovery_cycle_once),  # D3
            "return": await asyncio.to_thread(run_return_cycle_once),  # D4
        }))
    finally:
        await shutdown_observability()


if __name__ == "__main__":
    asyncio.run(_main())
