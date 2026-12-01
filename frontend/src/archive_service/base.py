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

    async def create_snapshot(
        self, url: str, *, crawl: Optional[dict[str, bool | int]] = None
    ) -> str:
        """Create a new archive snapshot of the given URL.

        Args:
            url: The URL to archive
            crawl: Optional crawl configuration dict

        Returns:
            The ID of the newly created snapshot

        Raises:
            NotImplementedError: If the service doesn't support creating snapshots
        """
        raise NotImplementedError(
            "This archive service does not support creating snapshots."
        )
