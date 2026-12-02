"""In-memory archive service for demo mode and testing.

Provides async search_snapshots that filters the in-memory snapshot list by
URL substring match (case-insensitive).
"""

import asyncio
from pathlib import Path
from collections.abc import Sequence
from typing import Optional
from uuid import uuid4
import os

from .base import ArchiveServiceBase
from .models import Snapshot, ArchiveDocument, Bookmark, FileInfo
from .demo import DEMO_SNAPSHOTS, DEMO_BOOKMARKS


class MockArchiveService(ArchiveServiceBase):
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

    async def search_snapshots(self, query: str) -> list[Snapshot]:
        """Return snapshots matching the query, newest first.

        Matching is case-insensitive substring search on the URL.
        Blank query returns all snapshots.
        """
        needle = query.strip().casefold()
        matches = [s for s in self._snapshots if needle in s.url.casefold()]
        return sorted(matches, key=lambda s: s.archived_at, reverse=True)

    async def delete_snapshots(self, snapshot_ids: Sequence[str]) -> None:
        removed = set(snapshot_ids)
        self._snapshots = tuple(
            snapshot for snapshot in self._snapshots if snapshot.id not in removed
        )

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

    async def create_snapshot(
        self,
        url: str,
        *,
        crawl: Optional[dict[str, bool | int]] = None,
        job_id: Optional[str] = None
    ) -> str:
        """Create a new archive snapshot of the given URL (mock).

        Args:
            url: The URL to archive
            crawl: Optional crawl configuration dict
            job_id: Optional job ID for cancellation support

        Returns:
            A mock snapshot ID
        """
        await asyncio.sleep(0.01)  # Simulate some delay
        return "demo-" + str(uuid4())

    def start_archive(
        self, url: str, *, crawl: Optional[dict[str, bool | int]] = None
    ):
        """Start a new archive capture (mock).

        Args:
            url: The URL to archive
            crawl: Optional crawl configuration

        Returns:
            A mock capture object

        Raises:
            NotImplementedError: This method is not implemented in the mock
        """
        raise NotImplementedError(
            "MockArchiveService does not support start_archive"
        )

    async def cancel_archive(self, job_id: str) -> bool:
        """Cancel an active archive job (mock).

        Args:
            job_id: The job ID to cancel

        Returns:
            True (always succeeds in mock mode)
        """
        return True

    async def export_archive(self, options: str, destination: str) -> str:
        """Export archive(s) to the specified destination (mock).

        Args:
            options: 'ALL' for all snapshots, or a specific snapshot ID
            destination: Directory to export to

        Returns:
            Path to the exported file
        """
        filename = "mock_export.zip"
        exported_path = os.path.join(destination, filename)
        await asyncio.sleep(0.01)  # Simulate some delay
        return exported_path