"""Abstract base class for archive service implementations."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Optional

from .models import Snapshot, ArchiveDocument, Bookmark, FileInfo


class ArchiveServiceBase(ABC):
    """Interface for archive services.

    All archive service implementations must inherit from this class and
    implement the abstract methods defined here.
    """

    @abstractmethod
    async def search_snapshots(self, query: str) -> list[Snapshot]:
        """Return snapshots matching the query, newest first.

        Args:
            query: Search string to match against snapshot URLs

        Returns:
            List of matching Snapshot objects
        """
        ...

    @abstractmethod
    async def delete_snapshots(self, snapshot_ids: Sequence[str]) -> None:
        """Delete the requested snapshots as a batch, or raise on failure."""
        ...

    @abstractmethod
    async def load_archive(self, snapshot: Snapshot) -> ArchiveDocument:
        """Load the archived HTML content for a snapshot.

        Args:
            snapshot: The Snapshot to load

        Returns:
            ArchiveDocument with the HTML source and optional local file path
        """
        ...

    @abstractmethod
    async def create_snapshot(
        self,
        url: str,
        *,
        crawl: Optional[dict[str, bool | int]] = None,
        job_id: Optional[str] = None,
    ) -> str:
        """Create a new archive snapshot of the given URL.

        Args:
            url: The URL to archive
            crawl: Optional crawl configuration dict
            job_id: Optional job ID for cancellation support

        Returns:
            The ID of the newly created snapshot

        Raises:
            NotImplementedError: If the service doesn't support creating snapshots
        """
        ...

    @abstractmethod
    def start_archive(
        self, url: str, *, crawl: Optional[dict[str, bool | int]] = None
    ):
        """Start a new archive capture, returning an ArchiveCapture object.

        Args:
            url: The URL to archive
            crawl: Optional crawl configuration

        Returns:
            ArchiveCapture object that can be cancelled

        Raises:
            NotImplementedError: If the service doesn't support starting archives
        """
        ...

    @abstractmethod
    async def cancel_archive(self, job_id: str) -> bool:
        """Cancel an active archive job.

        Args:
            job_id: The job ID to cancel

        Returns:
            True if cancellation was successful, False if job not found

        Raises:
            NotImplementedError: If the service doesn't support cancelling archives
        """
        ...

    @abstractmethod
    async def export_archive(self, options: str, destination: str) -> str:
        """Export archive(s) to the specified destination.

        Args:
            options: 'ALL' for all snapshots, or a specific snapshot ID
            destination: Directory to export to

        Returns:
            Path to the exported file

        Raises:
            NotImplementedError: If the service doesn't support exporting archives
        """
        ...

    @abstractmethod
    async def search_bookmarks(self, query: str) -> list[Bookmark]:
        """Search for bookmarks matching the query.

        Args:
            query: Search string to match against bookmark names

        Returns:
            List of matching Bookmark objects
        """
        ...

    @abstractmethod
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
        """
        ...

    @abstractmethod
    async def get_bookmark_info(self, bookmark_id: str) -> Bookmark:
        """Get information about a specific bookmark.

        Args:
            bookmark_id: The ID of the bookmark

        Returns:
            Bookmark with id, name, snapshot_id, and file_id
        """
        ...

    @abstractmethod
    async def delete_bookmark(self, bookmark_id: str) -> None:
        """Delete a bookmark.

        Args:
            bookmark_id: The ID of the bookmark to delete
        """
        ...

    @abstractmethod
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
            name: The new name (None to keep current)
            snapshot_id: The new snapshot ID (None to keep current)
            file_id: The new file ID (None to keep current)

        Returns:
            The updated Bookmark object
        """
        ...

    @abstractmethod
    async def get_snapshot_by_id(self, snapshot_id: str) -> Snapshot:
        """Get a snapshot by its ID.

        Args:
            snapshot_id: The ID of the snapshot

        Returns:
            The Snapshot object
        """
        ...

    @abstractmethod
    async def get_file_info(self, file_id: str) -> FileInfo:
        """Get information about a specific file.

        Args:
            file_id: The ID of the file

        Returns:
            FileInfo with metadata including parent snapshot ID
        """
        ...

    @abstractmethod
    async def load_file(self, file_id: str) -> ArchiveDocument:
        """Load the content of a specific file.

        Args:
            file_id: The ID of the file to load

        Returns:
            ArchiveDocument with the file content
        """
        ...

    @abstractmethod
    async def list_files(self, snapshot_id: str) -> list[FileInfo]:
        """List all files in a snapshot.

        Args:
            snapshot_id: The ID of the snapshot

        Returns:
            List of FileInfo objects
        """
        ...
