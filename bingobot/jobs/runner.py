"""Scheduled jobs declared in config/jobs.yaml. A failing job never stops the bot."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from ..service import BingoService

log = logging.getLogger(__name__)

Announce = Callable[[int, object], Awaitable[None]]


class JobRunner:
    def __init__(self, service: BingoService, jobs: list[dict], announce: Announce | None = None) -> None:
        self.service = service
        self.jobs = jobs
        self.announce = announce
        self._tasks: list[asyncio.Task] = []

    async def run_once(self, job: dict) -> None:
        """Run one job. Never raises."""
        name, kind = job.get("name", "?"), job.get("kind")
        try:
            if kind == "refresh_stats":
                changed = await asyncio.to_thread(self.service.refresh_stats)
                log.info("job finished", extra={"job": name, "changed": changed})
            elif kind == "refresh_theme":
                result = await asyncio.to_thread(self.service.refresh_theme)
                log.info("job finished", extra={"job": name, "changed": result.changed, "detail": result.message})
                channel_id = job.get("announce_channel_id")
                if result.changed and channel_id and self.announce and result.theme:
                    await self.announce(int(channel_id), result.theme)
            else:
                log.error("unknown job kind", extra={"job": name, "kind": kind})
        except Exception:  # noqa: BLE001 - scheduled jobs must never crash the bot
            log.exception("job failed", extra={"job": name})

    async def _loop(self, job: dict, first_delay_s: float) -> None:
        await asyncio.sleep(first_delay_s)
        interval = max(0.05, float(job.get("every_hours", 24))) * 3600
        while True:
            await self.run_once(job)
            await asyncio.sleep(interval)

    def start(self) -> None:
        for index, job in enumerate(self.jobs):
            self._tasks.append(asyncio.create_task(self._loop(job, 5 + index * 10)))

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
