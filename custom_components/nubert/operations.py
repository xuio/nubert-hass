"""Coalesce consecutive identical operations without reordering conflicting writes."""

import asyncio


class BusyError(Exception):
    """Too many different requests for one unit."""


class Requests:
    """One bounded queue per device. Cancelling one caller cannot abort shared work."""

    def __init__(self, spawn=asyncio.create_task, limit=24):
        self.spawn = spawn
        self.limit = limit
        self.lock = asyncio.Lock()
        self.pending = set()
        self.last = None
        self.key = None
        self.joined = 0

    async def submit(self, key, operation):
        if self.last is not None and not self.last.done() and self.key == key:
            self.joined += 1
            return await asyncio.shield(self.last)
        if len(self.pending) >= self.limit:
            raise BusyError

        async def run():
            async with self.lock:
                return await operation()

        task = self.spawn(run())
        self.pending.add(task)
        self.last = task
        self.key = key
        task.add_done_callback(self._finished)
        return await asyncio.shield(task)

    def _finished(self, task):
        self.pending.discard(task)
        if self.last is task:
            self.last = self.key = None
        if not task.cancelled():
            task.exception()  # A disconnected HTTP caller may be gone already.

    async def close(self):
        tasks = list(self.pending)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
