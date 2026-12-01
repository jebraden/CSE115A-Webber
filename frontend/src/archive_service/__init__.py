"""Archive service adapter for the shared WebberAPI.

This package provides the Snapshot dataclass, the ArchiveService that talks to
the backend, and a MockArchiveService for demo mode and testing.
"""

from .models import Snapshot, ArchiveDocument
from .base import ArchiveServiceBase
from .demo import DEMO_SNAPSHOTS, UI_DEMO_SNAPSHOTS
from .service import ArchiveService
from .mock import MockArchiveService

__all__ = [
    "Snapshot",
    "ArchiveDocument",
    "ArchiveServiceBase",
    "ArchiveService",
    "MockArchiveService",
    "DEMO_SNAPSHOTS",
    "UI_DEMO_SNAPSHOTS",
]
