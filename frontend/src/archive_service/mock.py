"""In-memory archive service for demo mode and testing.

Provides async search_snapshots that filters the in-memory snapshot list by
URL substring match (case-insensitive).
"""

import asyncio
from pathlib import Path
from typing import Optional, Sequence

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
