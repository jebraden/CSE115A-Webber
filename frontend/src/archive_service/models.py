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
