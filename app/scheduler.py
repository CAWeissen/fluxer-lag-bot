"""Recurring background tasks (birthdays, anniversaries, streak resets).

Phase 0: the wiring exists but no tasks are registered yet. Later phases add
coroutine tasks here; they are started/stopped with the bot's lifecycle.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

import fluxer

log = logging.getLogger(__name__)


class Scheduler:
    """Holds long-running background tasks tied to the bot's lifetime."""

    def __init__(self, bot: fluxer.Bot) -> None:
        self.bot = bot
        self._tasks: list[asyncio.Task[Any]] = []

    async def start(self) -> None:
        # No scheduled tasks yet — birthdays/anniversaries land in a later phase.
        log.info("Scheduler started (no tasks registered yet).")

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def add_task(self, coro: Coroutine[Any, Any, None]) -> None:
        """Schedule a coroutine as a managed background task."""
        self._tasks.append(asyncio.create_task(coro))