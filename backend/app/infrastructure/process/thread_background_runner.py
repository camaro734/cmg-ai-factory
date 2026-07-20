"""Adaptador del `BackgroundRunner` sobre un `ThreadPoolExecutor`.

Un agente pasa casi todo su tiempo esperando al subproceso de Claude Code (E/S),
así que un hilo por trabajo basta: no hace falta una cola externa ni un segundo
proceso para la primera fase del sistema de ejecuciones en segundo plano. El
número de hilos está acotado porque el propio `CommandLock` global ya impide más
de un agente a la vez en toda la fábrica (ver `agent_run_commands.py`); el
límite aquí es solo para que una entrega y un agente en background puedan
coexistir sin agotar hilos del proceso.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from app.core.logging import get_logger
from app.domain.ports.background_runner import BackgroundRunner

logger = get_logger(__name__)


class ThreadBackgroundRunner(BackgroundRunner):
    def __init__(self, max_workers: int = 4) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="afa-background"
        )

    def submit(self, job: Callable[[], None]) -> None:
        self._executor.submit(self._run_safely, job)

    @staticmethod
    def _run_safely(job: Callable[[], None]) -> None:
        try:
            job()
        except Exception:
            # Un trabajo en segundo plano que fallara sin control se perdería
            # sin dejar rastro: aquí no hay ninguna petición HTTP escuchando.
            logger.exception("trabajo_en_segundo_plano_fallo")

    def shutdown(self) -> None:
        """Espera a que terminen los trabajos en curso. Solo para el cierre ordenado."""
        self._executor.shutdown(wait=True)
