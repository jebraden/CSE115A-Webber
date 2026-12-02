"""Demo data for UI development and testing."""

from datetime import datetime, timezone
from pathlib import Path

from .models import Snapshot, Bookmark

# Locate bundled sample HTML relative to this file.
# This file is at: frontend/src/archive_service/demo.py
# parents[3] = repo root
_DEMO_ROOT = Path(__file__).resolve().parents[3] / "demo"

# Handcrafted demo snapshots for UI development and testing
DEMO_SNAPSHOTS: tuple[Snapshot, ...] = (
    Snapshot(
        "demo-001",
        "https://www.ucsc.edu/",
        datetime(2026, 10, 14, 16, 30, tzinfo=timezone.utc),
    ),
    Snapshot(
        "demo-002",
        "https://docs.python.org/3/",
        datetime(2026, 10, 15, 9, 15, tzinfo=timezone.utc),
    ),
    Snapshot(
        "demo-003",
        "https://www.ucsc.edu/",
        datetime(2026, 10, 16, 10, 0, tzinfo=timezone.utc),
    ),
    Snapshot(
        "demo-004",
        "https://example.org/articles/web-archives",
        datetime(2026, 10, 16, 12, 45, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "test2.html",
    ),
)

# Extended demo set with local HTML files for the central UI
UI_DEMO_SNAPSHOTS: tuple[Snapshot, ...] = tuple(
    Snapshot(
        s.id,
        s.url,
        s.archived_at,
        s.local_path or _DEMO_ROOT / "samples" / filename,
    )
    for s, filename in zip(
        DEMO_SNAPSHOTS,
        ("article.html", "reference.html", "gallery.html", "article.html"),
    )
) + (
    Snapshot(
        "sample-article",
        "https://garden.example/field-notes",
        datetime(2026, 10, 30, 19, 30, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/article.html",
    ),
    Snapshot(
        "sample-reference",
        "https://reference.example/archive-anatomy",
        datetime(2026, 10, 29, 18, 15, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/reference.html",
    ),
    Snapshot(
        "sample-gallery",
        "https://gallery.example/small-collections",
        datetime(2026, 10, 28, 17, 0, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/gallery.html",
    ),
    Snapshot(
        "sample-night",
        "https://journal.example/after-hours",
        datetime(2026, 10, 27, 22, 30, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/night.html",
    ),
    Snapshot(
        "sample-minimal",
        "https://plain.example/test-page",
        datetime(2026, 10, 26, 16, 0, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/minimal.html",
    ),
    Snapshot(
        "sample-video",
        "https://media.example/offline-video",
        datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        local_path=_DEMO_ROOT / "samples/video.html",
    ),
)

# Demo bookmarks for UI development and testing, referencing DEMO_SNAPSHOTS
DEMO_BOOKMARKS: tuple[Bookmark, ...] = (
    Bookmark(
        id="demo-bm-001",
        name="UCSC Homepage",
        snapshot_id="demo-001",
    ),
    Bookmark(
        id="demo-bm-002",
        name="Python Documentation",
        snapshot_id="demo-002",
    ),
    Bookmark(
        id="demo-bm-003",
        name="Web Archives Article",
        snapshot_id="demo-004",
    ),
)
