"""Archive service that adapts the WebberAPI to the UI contract.

Handles network communication with the Webber backend, converting API responses
into Snapshot and ArchiveDocument objects.
"""

import asyncio
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit

import httpx

from ..api import APIError, WebberAPI
from ..integration_errors import InvalidArchiveResponse
from .base import ArchiveServiceBase
from .models import Snapshot, ArchiveDocument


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

    async def _network(self, method, *args):
        await self._ready()

        # QtAsyncio implements task/executor APIs, not socket transports.
        # A bounded standard executor avoids QtAsyncio's executor wrapper,
        # which installs a Qt loop in its worker. Clients stay on a normal loop.
        def request():
            async def run():
                api = self.api_factory(
                    self.base_url,
                    timeout=httpx.Timeout(150, connect=5),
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
        self, url: str, *, crawl: Optional[dict[str, bool | int]] = None
    ) -> str:
        """Create a new archive snapshot of the given URL.

        Args:
            url: The URL to archive
            crawl: Optional crawl configuration dict with keys:
                   - enable: bool (default False)
                   - depth: int (max crawl depth)
                   - top_level_only: bool (only crawl same domain)

        Returns:
            The ID of the newly created snapshot

        Raises:
            APIError: On HTTP errors from the backend
        """
        return await self._network("_create_snapshot", url, crawl)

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
