"""Archive service adapter for the shared WebberAPI.

This module provides the Snapshot dataclass, the ArchiveService that talks to
the backend, and a MockArchiveService for demo mode and testing.
"""

import asyncio
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence
from urllib.parse import urlsplit

import httpx

from .api import APIError, WebberAPI
from .integration_errors import InvalidArchiveResponse


@dataclass(frozen=True)
class Snapshot:
    """A snapshot of an archived webpage.

    Attributes:
        id: Unique identifier for this snapshot
        url: The URL that was archived
        archived_at: When the snapshot was taken (timezone-aware)
        local_path: Optional local HTML file path for offline demo mode
    """

    id: str
    url: str
    archived_at: datetime
    local_path: Optional[Path] = None


@dataclass(frozen=True)
class Bookmark:
    """A bookmark pointing to a snapshot or file.

    Attributes:
        id: Unique identifier for this bookmark
        name: The bookmark's display name
        snapshot_id: Optional ID of the snapshot this bookmark points to
        file_id: Optional ID of the file this bookmark points to
    """

    id: str
    name: str
    snapshot_id: Optional[str] = None
    file_id: Optional[str] = None


@dataclass(frozen=True)
class ArchiveDocument:
    source: str
    local_path: Path | None = None
    url: str | None = None


@dataclass(frozen=True)
class FileInfo:
    """Metadata about a file in an archive snapshot.

    Attributes:
        id: Unique file identifier
        snapshot_id: The parent snapshot this file belongs to
        url: The file's URL path within the archive
        filename: Derived filename for display purposes
    """

    id: str
    snapshot_id: str
    url: str
    filename: str = ""


# Locate bundled sample HTML relative to this file
_DEMO_ROOT = Path(__file__).resolve().parents[2] / "demo"

# Handcrafted demo snapshots for UI development and testing
DEMO_SNAPSHOTS: tuple[Snapshot, ...] = (
    Snapshot(
        "demo-001",
        "https://www.ucsc.edu/",
        datetime(2026, 10, 14, 16, 30, tzinfo=timezone.utc),
    ),
    Snapshot(
        "demo-002",
        "https://docs.python.org/3/",
        datetime(2026, 10, 15, 9, 15, tzinfo=timezone.utc),
    ),
    Snapshot(
        "demo-003",
        "https://www.ucsc.edu/",
        datetime(2026, 10, 16, 10, 0, tzinfo=timezone.utc),
    ),
    Snapshot(
        "demo-004",
        "https://example.org/articles/web-archives",
        datetime(2026, 10, 16, 12, 45, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "test2.html",
    ),
)

# Extended demo set with local HTML files for the central UI
UI_DEMO_SNAPSHOTS: tuple[Snapshot, ...] = tuple(
    Snapshot(
        s.id,
        s.url,
        s.archived_at,
        s.local_path or _DEMO_ROOT / "samples" / filename,
    )
    for s, filename in zip(
        DEMO_SNAPSHOTS,
        ("article.html", "reference.html", "gallery.html", "article.html"),
    )
) + (
    Snapshot(
        "sample-article",
        "https://garden.example/field-notes",
        datetime(2026, 10, 30, 19, 30, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/article.html",
    ),
    Snapshot(
        "sample-reference",
        "https://reference.example/archive-anatomy",
        datetime(2026, 10, 29, 18, 15, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/reference.html",
    ),
    Snapshot(
        "sample-gallery",
        "https://gallery.example/small-collections",
        datetime(2026, 10, 28, 17, 0, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/gallery.html",
    ),
    Snapshot(
        "sample-night",
        "https://journal.example/after-hours",
        datetime(2026, 10, 27, 22, 30, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/night.html",
    ),
    Snapshot(
        "sample-minimal",
        "https://plain.example/test-page",
        datetime(2026, 10, 26, 16, 0, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/minimal.html",
    ),
)

# Demo bookmarks for UI development and testing, referencing DEMO_SNAPSHOTS
DEMO_BOOKMARKS: tuple[Bookmark, ...] = (
    Bookmark(
        id="demo-bm-001",
        name="UCSC Homepage",
        snapshot_id="demo-001",
    ),
    Bookmark(
        id="demo-bm-002",
        name="Python Documentation",
        snapshot_id="demo-002",
    ),
    Bookmark(
        id="demo-bm-003",
        name="Web Archives Article",
        snapshot_id="demo-004",
    ),
)


class MockArchiveService:
    """In-memory archive service for demo mode and testing.

    Provides async search_snapshots that filters the in-memory
    snapshot list by URL substring match (case-insensitive).
    """

    def __init__(
        self,
        snapshots: Optional[Sequence[Snapshot]] = None,
        bookmarks: Optional[Sequence[Bookmark]] = None,
        base_url: str = "http://localhost:8080",
    ):
        self._snapshots = (
            tuple(snapshots) if snapshots is not None else DEMO_SNAPSHOTS
        )
        self.base_url = base_url.removesuffix("/")
        self._bookmarks: dict[str, Bookmark] = {}
        # Populate with initial bookmarks (default to DEMO_BOOKMARKS if None)
        initial_bookmarks = (
            tuple(bookmarks) if bookmarks is not None else DEMO_BOOKMARKS
        )
        for bookmark in initial_bookmarks:
            self._bookmarks[bookmark.id] = bookmark
        self._bookmark_counter = len(self._bookmarks)
        # File support for navigation tests
        self._files: dict[str, FileInfo] = {}
        self._file_contents: dict[str, str] = {}
        self._file_counter = 0

    async def search_bookmarks(self, query: str) -> list[Bookmark]:
        """Return bookmarks matching the query, sorted by name.

        Matching is case-insensitive substring search on the name.
        Blank query returns all bookmarks.
        """
        needle = query.strip().casefold()
        matches = [
            b for b in self._bookmarks.values() if needle in b.name.casefold()
        ]
        return sorted(matches, key=lambda b: b.name.casefold())

    async def create_bookmark(
        self,
        name: str,
        *,
        snapshot_id: Optional[str] = None,
        file_id: Optional[str] = None,
    ) -> str:
        """Create a new bookmark.

        Args:
            name: The bookmark's display name
            snapshot_id: Optional ID of the snapshot to point to
            file_id: Optional ID of the file to point to

        Returns:
            The ID of the newly created bookmark

        Raises:
            ValueError: If neither snapshot_id nor file_id is provided
        """
        if snapshot_id is None and file_id is None:
            raise ValueError("A bookmark must point to a snapshot or file.")
        self._bookmark_counter += 1
        bookmark_id = f"bookmark-{self._bookmark_counter:03d}"
        bookmark = Bookmark(
            id=bookmark_id,
            name=name,
            snapshot_id=snapshot_id,
            file_id=file_id,
        )
        self._bookmarks[bookmark_id] = bookmark
        return bookmark_id

    async def get_bookmark_info(self, bookmark_id: str) -> Bookmark:
        """Get information about a specific bookmark.

        Args:
            bookmark_id: The ID of the bookmark

        Returns:
            The Bookmark object

        Raises:
            FileNotFoundError: If the bookmark does not exist
        """
        if bookmark_id not in self._bookmarks:
            raise FileNotFoundError(f"Bookmark not found: {bookmark_id}")
        return self._bookmarks[bookmark_id]

    async def delete_bookmark(self, bookmark_id: str) -> None:
        """Delete a bookmark.

        Args:
            bookmark_id: The ID of the bookmark to delete

        Raises:
            FileNotFoundError: If the bookmark does not exist
        """
        if bookmark_id not in self._bookmarks:
            raise FileNotFoundError(f"Bookmark not found: {bookmark_id}")
        del self._bookmarks[bookmark_id]

    async def update_bookmark(
        self,
        bookmark_id: str,
        *,
        name: Optional[str] = None,
        snapshot_id: Optional[str] = None,
        file_id: Optional[str] = None,
    ) -> Bookmark:
        """Update a bookmark's fields.

        Args:
            bookmark_id: The ID of the bookmark to update
            name: New name (None to keep current)
            snapshot_id: New snapshot ID (None to keep current)
            file_id: New file ID (None to keep current)

        Returns:
            The updated Bookmark object

        Raises:
            FileNotFoundError: If the bookmark does not exist
            ValueError: If both snapshot_id and file_id are provided
        """
        if bookmark_id not in self._bookmarks:
            raise FileNotFoundError(f"Bookmark not found: {bookmark_id}")
        if snapshot_id is not None and file_id is not None:
            raise ValueError(
                "A bookmark can only point to a snapshot or file, not both."
            )
        bookmark = self._bookmarks[bookmark_id]
        updated = Bookmark(
            id=bookmark.id,
            name=name if name is not None else bookmark.name,
            snapshot_id=(
                snapshot_id
                if snapshot_id is not None
                else bookmark.snapshot_id
            ),
            file_id=file_id if file_id is not None else bookmark.file_id,
        )
        self._bookmarks[bookmark_id] = updated
        return updated

    async def search_snapshots(self, query: str) -> list[Snapshot]:
        """Return snapshots matching the query, newest first.

        Matching is case-insensitive substring search on the URL.
        Blank query returns all snapshots.
        """
        needle = query.strip().casefold()
        matches = [s for s in self._snapshots if needle in s.url.casefold()]
        return sorted(matches, key=lambda s: s.archived_at, reverse=True)

    async def load_archive(self, snapshot: Snapshot) -> ArchiveDocument:
        """Load archived HTML from the snapshot's local path.

        Args:
            snapshot: The snapshot to load (must have local_path set)

        Returns:
            ArchiveDocument with the HTML source and local path

        Raises:
            FileNotFoundError: If snapshot.local_path is None or file doesn't exist
        """
        if snapshot.local_path is None:
            raise FileNotFoundError("This snapshot has no saved HTML file.")
        path = Path(snapshot.local_path).resolve()
        source = await asyncio.to_thread(
            path.read_text, encoding="utf-8", errors="replace"
        )
        return ArchiveDocument(source, local_path=path)

    async def get_snapshot_by_id(self, snapshot_id: str) -> Snapshot:
        """Get a snapshot by its ID.

        Args:
            snapshot_id: The ID of the snapshot

        Returns:
            The Snapshot object

        Raises:
            FileNotFoundError: If the snapshot does not exist
        """
        for snapshot in self._snapshots:
            if snapshot.id == snapshot_id:
                return snapshot
        raise FileNotFoundError(f"Snapshot not found: {snapshot_id}")

    def add_file(
        self,
        snapshot_id: str,
        url: str,
        content: str,
        *,
        filename: Optional[str] = None,
    ) -> str:
        """Add a file to the mock service for testing.

        Args:
            snapshot_id: The parent snapshot ID
            url: The file URL path
            content: The file content
            filename: Optional filename (derived from URL if not provided)

        Returns:
            The file ID
        """
        self._file_counter += 1
        file_id = f"file-{self._file_counter:03d}"
        if filename is None:
            filename = url.rstrip("/").rsplit("/", 1)[-1] or file_id
        info = FileInfo(
            id=file_id,
            snapshot_id=snapshot_id,
            url=url,
            filename=filename,
        )
        self._files[file_id] = info
        self._file_contents[file_id] = content
        return file_id

    async def get_file_info(self, file_id: str) -> FileInfo:
        """Get information about a specific file.

        Args:
            file_id: The ID of the file

        Returns:
            FileInfo with metadata including parent snapshot ID

        Raises:
            FileNotFoundError: If the file does not exist
        """
        if file_id not in self._files:
            raise FileNotFoundError(f"File not found: {file_id}")
        return self._files[file_id]

    async def load_file(self, file_id: str) -> ArchiveDocument:
        """Load the content of a specific file.

        Args:
            file_id: The ID of the file to load

        Returns:
            ArchiveDocument with the file content

        Raises:
            FileNotFoundError: If the file does not exist
        """
        if file_id not in self._files:
            raise FileNotFoundError(f"File not found: {file_id}")
        content = self._file_contents[file_id]
        info = self._files[file_id]
        return ArchiveDocument(
            content,
            url=info.url,
        )

    async def list_files(self, snapshot_id: str) -> list[FileInfo]:
        """List all files in a snapshot.

        Args:
            snapshot_id: The ID of the snapshot

        Returns:
            List of FileInfo objects
        """
        return [
            info
            for info in self._files.values()
            if info.snapshot_id == snapshot_id
        ]


class ArchiveService:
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
            url=self.base_url + page.url,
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
            url=info.url,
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
            url=self.base_url + info.url,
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
                url=info.url,
                filename=info.path.rstrip("/").rsplit("/", 1)[-1] or info.id,
            )
            for info in file_infos
        ]
