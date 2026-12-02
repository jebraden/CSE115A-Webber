"""Archive service that adapts the WebberAPI to the UI contract.

Handles network communication with the Webber backend, converting API responses
into Snapshot and ArchiveDocument objects.
"""

import asyncio
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from collections.abc import Sequence
from typing import Optional
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from ..api import (
    APIError,
    Interval,
    StatisticsLimitsResponse,
    StatisticsResponse,
    WebberAPI,
)
from ..integration_errors import InvalidArchiveResponse
from .base import ArchiveServiceBase
from .models import Snapshot, ArchiveDocument, Bookmark, FileInfo


def _replay_path(path: str) -> str:
    # Match the on-disk scheme/host layout used by relative asset references.
    return re.sub(r"^(/data/[^/]+/)(https?)://", r"\g<1>\g<2>/", path)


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

    async def statistics(self, intervals: list[Interval]) -> StatisticsResponse:
        return await self._network("_statistics", intervals)

    async def statistics_limits(self) -> StatisticsLimitsResponse:
        return await self._network("_statistics_limits")

    @staticmethod
    async def _statistics(api: WebberAPI, intervals: list[Interval]) -> StatisticsResponse:
        return await api.statistics(intervals)

    @staticmethod
    async def _statistics_limits(api: WebberAPI) -> StatisticsLimitsResponse:
        return await api.statistics_limits()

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
        self,
        url: str,
        *,
        crawl: Optional[dict[str, bool | int]] = None,
        job_id: str = None,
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
            "_create_snapshot",
            url,
            crawl,
            job_id,
            read_timeout=None if job_id is not None else 150,
        )

    async def search_bookmarks(self, query: str) -> list[Bookmark]:
        """Search for bookmarks matching the query.

        Performs a case-insensitive literal substring search against bookmark names.
        Returns bookmarks sorted by name ascending.

        Args:
            query: Search string (name substring to match)

        Returns:
            List of matching Bookmark objects

        Raises:
            APIError: On HTTP errors from the backend
            InvalidArchiveResponse: If the backend returns malformed data
        """
        return await self._network("_search_bookmarks", query)

    async def create_bookmark(
        self,
        name: str,
        *,
        snapshot_id: Optional[str] = None,
        file_id: Optional[str] = None,
    ) -> str:
        """Create a new bookmark pointing to a snapshot or file.

        Args:
            name: The bookmark's display name
            snapshot_id: Optional ID of the snapshot this bookmark points to
            file_id: Optional ID of the file this bookmark points to

        Returns:
            The ID of the newly created bookmark

        Raises:
            APIError: On HTTP errors from the backend
            ValueError: If both snapshot_id and file_id are provided
        """
        return await self._network(
            "_create_bookmark", name, snapshot_id, file_id
        )

    async def get_bookmark_info(self, bookmark_id: str) -> Bookmark:
        """Get information about a specific bookmark.

        Args:
            bookmark_id: The ID of the bookmark to query

        Returns:
            Bookmark with id, name, snapshot_id, and file_id

        Raises:
            APIError: On HTTP errors from the backend
            InvalidArchiveResponse: If the bookmark structure is invalid
        """
        return await self._network("_get_bookmark_info", bookmark_id)

    async def delete_bookmark(self, bookmark_id: str) -> None:
        """Delete a bookmark.

        Args:
            bookmark_id: The ID of the bookmark to delete

        Raises:
            APIError: On HTTP errors from the backend
        """
        await self._network("_delete_bookmark", bookmark_id)

    async def update_bookmark(
        self,
        bookmark_id: str,
        *,
        name: Optional[str] = None,
        snapshot_id: Optional[str] = None,
        file_id: Optional[str] = None,
    ) -> Bookmark:
        """Update a bookmark's fields.

        Only provided (not None) fields will be updated. Other fields are not
        changed. The API enforces that only one of snapshot_id or file_id may
        be passed.

        Args:
            bookmark_id: The ID of the bookmark to update
            name: The new name of the bookmark
            snapshot_id: The new snapshot the bookmark should point at
            file_id: The new file the bookmark should point at

        Returns:
            The updated Bookmark object

        Raises:
            APIError: On HTTP errors from the backend
            InvalidArchiveResponse: If the bookmark structure is invalid
        """
        return await self._network(
            "_update_bookmark", bookmark_id, name, snapshot_id, file_id
        )

    async def delete_snapshots(self, snapshot_ids: Sequence[str]) -> None:
        await self._network("_delete_snapshots", snapshot_ids)

    async def _delete_snapshots(self, api, snapshot_ids: Sequence[str]) -> None:
        await api.delete_snapshots(snapshot_ids)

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

    async def get_snapshot_by_id(self, snapshot_id: str) -> Snapshot:
        """Get a snapshot by its ID.

        Args:
            snapshot_id: The ID of the snapshot

        Returns:
            The Snapshot object

        Raises:
            APIError: On HTTP errors from the backend
        """
        return await self._network("_get_snapshot_by_id", snapshot_id)

    async def get_file_info(self, file_id: str) -> FileInfo:
        """Get information about a specific file in an archive.

        Args:
            file_id: The ID of the file

        Returns:
            FileInfo with metadata including parent snapshot ID

        Raises:
            APIError: On HTTP errors from the backend
        """
        return await self._network("_get_file_info", file_id)

    async def load_file(self, file_id: str) -> ArchiveDocument:
        """Load the content of a specific file.

        Args:
            file_id: The ID of the file to load

        Returns:
            ArchiveDocument with the file content and URL

        Raises:
            APIError: On HTTP errors from the backend
        """
        return await self._network("_load_file", file_id)

    async def list_files(self, snapshot_id: str) -> list[FileInfo]:
        """List all files in a snapshot with their metadata.

        Args:
            snapshot_id: The ID of the snapshot

        Returns:
            List of FileInfo objects for all files in the snapshot

        Raises:
            APIError: On HTTP errors from the backend
        """
        return await self._network("_list_files", snapshot_id)

    def start_archive(
        self, url: str, *, crawl: Optional[dict[str, bool | int]] = None
    ):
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
        self, api, url: str, crawl: Optional[dict] = None, job_id: str = None
    ) -> str:
        """Internal method: create snapshot using the provided API client."""
        if job_id is None:
            return await api.create_snapshot(url, "GET", crawl=crawl)
        return await api.create_snapshot(
            url, "GET", crawl=crawl, job_id=job_id
        )

    async def _search_bookmarks(self, api, query: str) -> list[Bookmark]:
        """Internal method: search bookmarks using the provided API client."""
        # The UI promises literal, case-insensitive substrings. The backend
        # accepts a regex; escape user input before crossing that boundary.
        pattern = "(?i)" + re.escape(query.strip())
        ids = await api.search_bookmarks(name=pattern)

        bookmarks = []
        for bookmark_id in ids:
            try:
                info = await api.get_bookmark_info(bookmark_id)
            except APIError as error:
                if error.code == 404:
                    # Another request may have deleted this bookmark
                    continue
                raise
            bookmarks.append(
                Bookmark(
                    id=info.id,
                    name=info.name,
                    snapshot_id=info.snapshot_id,
                    file_id=info.file_id,
                )
            )

        return sorted(
            bookmarks,
            key=lambda b: (b.name.casefold(), b.id),
        )

    async def _create_bookmark(
        self,
        api,
        name: str,
        snapshot_id: Optional[str],
        file_id: Optional[str],
    ) -> str:
        """Internal method: create bookmark using the provided API client."""
        if snapshot_id is not None and file_id is not None:
            raise ValueError(
                "A bookmark can only point to a snapshot or file, not both."
            )
        return await api.create_bookmark(
            name, snapshot_id=snapshot_id, file_id=file_id
        )

    async def _get_bookmark_info(self, api, bookmark_id: str) -> Bookmark:
        """Internal method: get bookmark info using the provided API client."""
        info = await api.get_bookmark_info(bookmark_id)
        return Bookmark(
            id=info.id,
            name=info.name,
            snapshot_id=info.snapshot_id,
            file_id=info.file_id,
        )

    async def _delete_bookmark(self, api, bookmark_id: str) -> None:
        """Internal method: delete bookmark using the provided API client."""
        await api.delete_bookmark(bookmark_id)

    async def _update_bookmark(
        self,
        api,
        bookmark_id: str,
        name: Optional[str],
        snapshot_id: Optional[str],
        file_id: Optional[str],
    ) -> Bookmark:
        """Internal method: update bookmark using the provided API client."""
        if snapshot_id is not None and file_id is not None:
            raise ValueError(
                "A bookmark can only point to a snapshot or file, not both."
            )
        info = await api.update_bookmark(
            bookmark_id,
            name=name,
            snapshot_id=snapshot_id,
            file_id=file_id,
        )
        return Bookmark(
            id=info.id,
            name=info.name,
            snapshot_id=info.snapshot_id,
            file_id=info.file_id,
        )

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
            url=self.base_url + _replay_path(page.url),
        )

    async def _get_snapshot_by_id(self, api, snapshot_id: str) -> Snapshot:
        """Internal method: get snapshot by ID using the provided API client."""
        info = await api.get_snapshot_info(snapshot_id)
        timestamp = info.end_time or info.start_time
        if timestamp is None:
            raise InvalidArchiveResponse()

        archived_at = datetime.fromtimestamp(
            timestamp.sec + timestamp.nsec / 1e9, timezone.utc
        )
        return Snapshot(
            id=info.id,
            url=info.url,
            archived_at=archived_at,
        )

    async def _get_file_info(self, api, file_id: str) -> FileInfo:
        """Internal method: get file info using the provided API client."""
        info = await api.get_file_info(file_id)
        # Derive filename from URL path or use the file ID
        filename = info.path.rstrip("/").rsplit("/", 1)[-1] or info.id
        return FileInfo(
            id=info.id,
            snapshot_id=info.snapshot,
            url=_replay_path(info.url),
            filename=filename,
        )

    async def _load_file(self, api, file_id: str) -> ArchiveDocument:
        """Internal method: load file using the provided API client."""
        # Get file metadata first
        info = await api.get_file_info(file_id)

        # Get file content
        response = await api.get_file_data(file_id)
        if response.status_code != 200:
            raise APIError(response.status_code, response.text)

        return ArchiveDocument(
            response.text,
            url=self.base_url + _replay_path(info.url),
        )

    async def _list_files(self, api, snapshot_id: str) -> list[FileInfo]:
        """Internal method: list all files in a snapshot."""
        info = await api.get_snapshot_info(snapshot_id)
        file_ids = info.files

        # Fetch file info for all files in parallel
        file_infos = await asyncio.gather(
            *(api.get_file_info(file_id) for file_id in file_ids)
        )

        return [
            FileInfo(
                id=info.id,
                snapshot_id=info.snapshot,
                url=_replay_path(info.url),
                filename=info.path.rstrip("/").rsplit("/", 1)[-1] or info.id,
            )
            for info in file_infos
        ]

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

    async def _export_archive(
        self, api, options: str, destination: str
    ) -> str:
        """Internal method: export archive using the provided API client."""
        res = await api.export_archive(options)
        filename = res.filename
        destination = os.path.join(destination, filename)

        with open(destination, "wb") as exported_archive:
            exported_archive.write(res.file_dat)
        return destination
