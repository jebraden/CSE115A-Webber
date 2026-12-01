"""Data models for the archive service."""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from datetime import datetime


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
class ArchiveDocument:
    source: str
    local_path: Path | None = None
    url: str | None = None
