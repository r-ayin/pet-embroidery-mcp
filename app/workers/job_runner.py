"""Async background worker queue with SQLite-backed progress."""

from __future__ import annotations

import asyncio
import logging
import traceback
from typing import Any

log = logging.getLogger(__name__)


class JobRunner:
    def __init__(self, service: Any, workers: int | None = None):
        self.service = service
        self.worker_count = max(1, int(workers or getattr(service.settings, "job_workers", 2) or 2))
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._tasks: list[asyncio.Task[None]] = []
        self._started = False

    @property
    def active(self) -> bool:
        return self._started and any(not task.done() for task in self._tasks)

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        for index in range(self.worker_count):
            self._tasks.append(asyncio.create_task(self._worker(index), name=f"embroidery-job-{index}"))
        log.info("job runner started with %s workers", self.worker_count)

    async def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        log.info("job runner stopped")

    async def enqueue(self, job_id: str) -> None:
        await self.queue.put(job_id)
        log.info("job %s enqueued (queue=%s)", job_id, self.queue.qsize())

    async def _worker(self, index: int) -> None:
        while True:
            job_id = await self.queue.get()
            try:
                await self.service.run_job_now(job_id)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the worker alive
                log.error("worker %s crashed on job %s:\n%s", index, job_id, traceback.format_exc())
                self.service.fail_job_unexpected(job_id, traceback.format_exc())
            finally:
                self.queue.task_done()
