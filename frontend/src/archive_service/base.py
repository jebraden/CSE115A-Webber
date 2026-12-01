"""Abstract base class for archive service implementations."""

from abc import ABC, abstractmethod
from typing import Optional

from .models import Snapshot, ArchiveDocument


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
        job_id: Optional[str] = None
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
