"""Cancellation state shared by the save and cancel HTTP requests."""

import asyncio
from threading import Lock
from uuid import UUID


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

    def run(self, capture_page):
        """Run a no-argument callable that returns the page capture coroutine."""
        return asyncio.run(self._run(capture_page))

    async def _run(self, capture_page):
        with self._lock:
            if self._cancelled:
                raise asyncio.CancelledError
            self._running = asyncio.get_running_loop(), asyncio.current_task()
        try:
            return await capture_page()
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


class ArchiveJobs:
    """Track active jobs for one backend app."""

    def __init__(self):
        self._lock = Lock()
        self._jobs: dict[UUID, ArchiveJob] = {}

    def register(self, job_id: UUID) -> ArchiveJob | None:
        with self._lock:
            if job_id in self._jobs:
                return None
            job = ArchiveJob()
            self._jobs[job_id] = job
            return job

    def remove(self, job_id: UUID):
        with self._lock:
            del self._jobs[job_id]

    def cancel(self, job_id: UUID) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
        return job is not None and job.cancel()
