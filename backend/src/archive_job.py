"""Cancellation state shared by the save and cancel HTTP requests."""

import asyncio
from threading import Lock


class ArchiveJob:
    def __init__(self):
        self._lock = Lock()
        self._running = None
        self._cancelled = False
        self._committed = False

    def cancel(self):
        with self._lock:
            if self._committed:
                return False
            if not self._cancelled:
                self._cancelled = True
                if self._running is not None:
                    loop, task = self._running
                    loop.call_soon_threadsafe(task.cancel)
            return True

    async def run(self, archive, url):
        with self._lock:
            if self._cancelled:
                raise asyncio.CancelledError
            self._running = asyncio.get_running_loop(), asyncio.current_task()
        try:
            return await archive(url)
        finally:
            with self._lock:
                self._running = None

    def commit(self, db):
        # The save and cancel requests agree on which operation won.
        with self._lock:
            if self._cancelled:
                raise asyncio.CancelledError
            db.commit()
            self._committed = True
