"""Scheduled jobs declared in config/jobs.yaml. A failing job never stops the bot."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from pathlib import Path

from ..service import BingoService
from ..verify.ocr import sweep_temp

log = logging.getLogger(__name__)

Announce = Callable[[int, object], Awaitable[None]]
DeleteMessage = Callable[[int, int], Awaitable[bool]]  # (channel_id, message_id) -> deleted or already gone


class JobRunner:
    def __init__(
        self,
        service: BingoService,
        jobs: list[dict],
        announce: Announce | None = None,
        delete_message: DeleteMessage | None = None,
        temp_dir: Path | None = None,
    ) -> None:
        self.service = service
        self.jobs = jobs
        self.announce = announce
        self.delete_message = delete_message
        self.temp_dir = temp_dir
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
            elif kind == "cleanup":
                await self._cleanup(name)
            else:
                log.error("unknown job kind", extra={"job": name, "kind": kind})
        except Exception:  # noqa: BLE001 - scheduled jobs must never crash the bot
            log.exception("job failed", extra={"job": name})

    async def _cleanup(self, name: str) -> None:
        """Delete expired event data, due review messages (with their screenshots) and stray temp files."""
        result = await asyncio.to_thread(self.service.purge)
        deleted = 0
        for guild, channel, message in result.messages:
            if self.delete_message is None:
                break
            try:
                if await self.delete_message(channel, message):
                    self.service.confirm_deleted(guild, message)
                    deleted += 1
            except Exception:  # noqa: BLE001 - one stubborn message must not stop the rest
                log.exception("could not delete message", extra={"job": name, "message_id": message})
        swept = await asyncio.to_thread(sweep_temp, self.temp_dir, 600) if self.temp_dir else 0
        log.info("job finished", extra={"job": name, "events_purged": len(result.events_removed),
                                        "messages_deleted": deleted, "temp_files_swept": swept})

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
