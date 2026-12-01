"""Archive service that adapts the WebberAPI to the UI contract.

Handles network communication with the Webber backend, converting API responses
into Snapshot and ArchiveDocument objects.
"""

import asyncio
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from ..api import APIError, WebberAPI
from ..integration_errors import InvalidArchiveResponse
from .base import ArchiveServiceBase
from .models import Snapshot, ArchiveDocument


class ArchiveCapture:
    """One save request and its matching cancellation request."""

    def __init__(self, service, url, crawl, job_id):
        self._service = service
        self._url = url
        self._crawl = crawl
        self._job_id = job_id

    async def result(self):
        return await self._service.create_snapshot(
            self._url, crawl=self._crawl, job_id=self._job_id
        )

    async def cancel(self):
        return await self._service.cancel_archive(self._job_id)


class ArchiveService(ArchiveServiceBase):
    """Archive service that adapts the WebberAPI to the UI contract.

    Handles network communication with the Webber backend, converting API
    responses into Snapshot and ArchiveDocument objects.
    """

    def __init__(
        self,
        base_url: str,
        *,
        wait_ready=None,
        api_factory=WebberAPI,
    ):
        """Initialize the archive service.

        Args:
            base_url: The base URL of the backend
            wait_ready: Optional coroutine factory to await before network calls
            api_factory: Factory function to create API clients (default: WebberAPI)
        """
        self.base_url = base_url.removesuffix("/")
        self.wait_ready = wait_ready
        self.api_factory = api_factory
        self._http_workers = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="webber-http"
        )

    def close(self):
        """Shut down the HTTP worker threads."""
        self._http_workers.shutdown(wait=False, cancel_futures=True)

    async def _ready(self):
        if self.wait_ready is not None:
            await self.wait_ready()

    async def _network(self, method, *args, read_timeout=150):
        await self._ready()

        # QtAsyncio implements task/executor APIs, not socket transports.
        # A bounded standard executor avoids QtAsyncio's executor wrapper,
        # which installs a Qt loop in its worker. Clients stay on a normal loop.
        def request():
            async def run():
                api = self.api_factory(
                    self.base_url,
                    timeout=httpx.Timeout(150, connect=5, read=read_timeout),
                    trust_env=False,
                )
                try:
                    return await getattr(self, method)(api, *args)
                finally:
                    await api.aclose()

            return asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)

        return await asyncio.wrap_future(self._http_workers.submit(request))

    async def search_snapshots(self, query: str) -> list[Snapshot]:
        """Search for snapshots matching the query.

        Performs a case-insensitive literal substring search against snapshot URLs.
        Returns snapshots sorted by archived_at descending, then by id descending.

        Args:
            query: Search string (URL substring to match)

        Returns:
            List of matching Snapshot objects

        Raises:
            APIError: On HTTP errors from the backend
            InvalidArchiveResponse: If the backend returns malformed data
        """
        return await self._network("_search_snapshots", query)

    async def create_snapshot(
        self, url: str, *, crawl: Optional[dict[str, bool | int]] = None, job_id: str = None
    ) -> str:
        """Create a new archive snapshot of the given URL.

        Args:
            url: The URL to archive
            crawl: Optional crawl configuration dict with keys:
                   - enable: bool (default False)
                   - depth: int (max crawl depth)
                   - top_level_only: bool (only crawl same domain)
            job_id: Optional job ID for cancellation support

        Returns:
            The ID of the newly created snapshot

        Raises:
            APIError: On HTTP errors from the backend
        """
        return await self._network(
            "_create_snapshot", url, crawl, job_id,
            read_timeout=None if job_id is not None else 150,
        )

    async def load_archive(self, snapshot: Snapshot) -> ArchiveDocument:
        """Load the archived HTML content for a snapshot.

        Finds the primary HTML page in the snapshot and returns its content.

        Args:
            snapshot: The Snapshot to load

        Returns:
            ArchiveDocument with the HTML source and optional local file path

        Raises:
            FileNotFoundError: If the snapshot has no HTML content
            APIError: On HTTP errors from the backend
            InvalidArchiveResponse: If the snapshot structure is invalid
        """
        return await self._network("_load_archive", snapshot)

    async def _search_snapshots(self, api, query: str) -> list[Snapshot]:
        """Internal method: search snapshots using the provided API client."""
        # The UI promises literal, case-insensitive substrings. The backend
        # accepts a regex; escape user input before crossing that boundary.
        pattern = "(?i)" + re.escape(query.strip())
        ids = await api.search_snapshots(url=pattern)

        snapshots = []
        for snapshot_id in ids:
            try:
                info = await api.get_snapshot_info(snapshot_id)
            except APIError as error:
                if error.code == 404:
                    # Another request may have deleted this snapshot
                    continue
                raise

            timestamp = info.end_time or info.start_time
            if timestamp is None:
                raise InvalidArchiveResponse()

            archived_at = datetime.fromtimestamp(
                timestamp.sec + timestamp.nsec / 1e9, timezone.utc
            )
            snapshots.append(
                Snapshot(
                    id=info.id,
                    url=info.url,
                    archived_at=archived_at,
                )
            )

        return sorted(
            snapshots,
            key=lambda s: (s.archived_at, s.id),
            reverse=True,
        )

    async def _create_snapshot(
        self, api, url: str, crawl: Optional[dict] = None
    ) -> str:
        """Internal method: create snapshot using the provided API client."""
        return await api.create_snapshot(url, "GET", crawl=crawl)

    async def _load_archive(self, api, snapshot: Snapshot) -> ArchiveDocument:
        """Internal method: load archive using the provided API client."""
        details = await api.get_snapshot_info(snapshot.id)

        # Fetch file info for all files in parallel
        file_infos = await asyncio.gather(
            *(api.get_file_info(file_id) for file_id in details.files)
        )

        # Filter for HTML files with 2xx status codes
        html_files = [
            info
            for info in file_infos
            if 200 <= info.response.code < 300
            and any(
                name.lower() == "content-type"
                and any("text/html" in entry.lower() for entry in values)
                for name, values in info.response.headers.items()
            )
        ]

        if not html_files:
            raise FileNotFoundError("This snapshot has no saved HTML page.")

        # Sort by relevance: same host first, same path first, then earliest time
        original = urlsplit(snapshot.url)
        html_files.sort(
            key=lambda info: (
                info.host != original.hostname,
                info.path.lstrip("/") != original.path.lstrip("/"),
                (
                    (info.request.sent_time.sec, info.request.sent_time.nsec)
                    if info.request.sent_time is not None
                    else (0, 0)
                ),
            )
        )

        page = html_files[0]

        # Validate that the file belongs to this snapshot
        if not page.url.startswith("/data/" + snapshot.id + "/"):
            raise InvalidArchiveResponse()

        response = await api.get_file_data(page.id)
        if response.status_code != 200:
            raise APIError(response.status_code, response.text)

        return ArchiveDocument(
            response.text,
            url=self.base_url + page.url,
        )

    def start_archive(self, url, *, crawl=None):
        """Start a new archive capture, returning an ArchiveCapture object.

        Args:
            url: The URL to archive
            crawl: Optional crawl configuration

        Returns:
            ArchiveCapture object that can be cancelled
        """
        return ArchiveCapture(self, url, crawl, str(uuid4()))

    async def cancel_archive(self, job_id: str) -> bool:
        """Cancel an active archive job.

        Args:
            job_id: The job ID to cancel

        Returns:
            True if cancellation was successful, False if job not found
        """
        return await self._network("_cancel_archive", job_id)

    async def export_archive(self, options: str, destination: str) -> str:
        """Export archive(s) to the specified destination.

        Args:
            options: 'ALL' for all snapshots, or a specific snapshot ID
            destination: Directory to export to

        Returns:
            Path to the exported file
        """
        return await self._network("_export_archive", options, destination)

    async def _create_snapshot(
        self, api, url: str, crawl: Optional[dict] = None, job_id: str = None,
        read_timeout: int = 150,
    ) -> str:
        """Internal method: create snapshot using the provided API client."""
        if job_id is None:
            return await api.create_snapshot(url, "GET", crawl=crawl)
        return await api.create_snapshot(url, "GET", crawl=crawl, job_id=job_id)

    async def _cancel_archive(self, api, job_id: str) -> bool:
        """Internal method: cancel archive job.

        Retry only 404 (a job ID that is not active yet). A quick Cancel
        can reach the backend before the save has registered the job.
        """
        async with asyncio.timeout(5):
            for _ in range(10):
                if await api.cancel_archive(job_id):
                    return True
                await asyncio.sleep(0.1)
        return False

    async def _export_archive(self, api, options: str, destination: str) -> str:
        """Internal method: export archive using the provided API client."""
        res = await api.export_archive(options)
        filename = res.filename
        destination = os.path.join(destination, filename)

        with open(destination, "wb") as exported_archive:
            exported_archive.write(res.file_dat)
        return destination
