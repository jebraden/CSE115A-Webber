"""In-memory archive service for demo mode and testing.

Provides async search_snapshots that filters the in-memory snapshot list by
URL substring match (case-insensitive).
"""

import asyncio
from pathlib import Path
from typing import Optional, Sequence
from uuid import uuid4
import os

from .base import ArchiveServiceBase
from .models import Snapshot, ArchiveDocument
from .demo import DEMO_SNAPSHOTS


class MockArchiveService(ArchiveServiceBase):
    """In-memory archive service for demo mode and testing.

    Provides async search_snapshots that filters the in-memory
    snapshot list by URL substring match (case-insensitive).
    """

    def __init__(self, snapshots: Optional[Sequence[Snapshot]] = None):
        self._snapshots = (
            tuple(snapshots) if snapshots is not None else DEMO_SNAPSHOTS
        )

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
