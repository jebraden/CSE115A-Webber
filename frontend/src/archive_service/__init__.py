"""Archive service adapter for the shared WebberAPI.

This package provides the Snapshot dataclass, the ArchiveService that talks to
the backend, and a MockArchiveService for demo mode and testing.
"""

from .models import Snapshot, ArchiveDocument, Bookmark, FileInfo
from .base import ArchiveServiceBase
from .demo import DEMO_SNAPSHOTS, UI_DEMO_SNAPSHOTS, DEMO_BOOKMARKS
from .service import ArchiveService, InvalidArchiveResponse
from .mock import MockArchiveService

__all__ = [
    "Snapshot",
    "ArchiveDocument",
    "Bookmark",
    "FileInfo",
    "ArchiveServiceBase",
    "ArchiveService",
    "InvalidArchiveResponse",
    "MockArchiveService",
    "DEMO_SNAPSHOTS",
    "UI_DEMO_SNAPSHOTS",
    "DEMO_BOOKMARKS",
]
