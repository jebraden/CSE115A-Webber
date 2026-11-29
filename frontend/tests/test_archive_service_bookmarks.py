"""Tests for bookmark functions in ArchiveService and MockArchiveService."""

from types import SimpleNamespace
import re

import httpx
import pytest

from frontend.src.api import APIError, WebberAPI
from frontend.src.archive_service import (
    ArchiveService,
    Bookmark,
    MockArchiveService,
)

# =============================================================================
# MockArchiveService tests
# =============================================================================


@pytest.mark.asyncio
async def test_mock_default_bookmarks_loaded():
    """Test that MockArchiveService loads DEMO_BOOKMARKS by default."""
    from frontend.src.archive_service import DEMO_BOOKMARKS
    
    service = MockArchiveService()
    results = await service.search_bookmarks("")
    
    assert len(results) == len(DEMO_BOOKMARKS)
    assert {b.id for b in results} == {b.id for b in DEMO_BOOKMARKS}


@pytest.mark.asyncio
async def test_mock_create_bookmark_with_snapshot():
    """Test creating a bookmark pointing to a snapshot."""
    service = MockArchiveService(bookmarks=[])
    bookmark_id = await service.create_bookmark(
        "My Snapshot", snapshot_id="snap-123"
    )

    assert bookmark_id.startswith("bookmark-")
    assert int(bookmark_id.split("-")[1]) == 1

    # Verify it was stored
    bookmark = await service.get_bookmark_info(bookmark_id)
    assert bookmark.name == "My Snapshot"
    assert bookmark.snapshot_id == "snap-123"
    assert bookmark.file_id is None


@pytest.mark.asyncio
async def test_mock_create_bookmark_with_file():
    """Test creating a bookmark pointing to a file."""
    service = MockArchiveService(bookmarks=[])
    bookmark_id = await service.create_bookmark("My File", file_id="file-456")

    bookmark = await service.get_bookmark_info(bookmark_id)
    assert bookmark.name == "My File"
    assert bookmark.file_id == "file-456"
    assert bookmark.snapshot_id is None


@pytest.mark.asyncio
async def test_mock_create_bookmark_requires_target():
    """Test that creating a bookmark without snapshot_id or file_id raises error."""
    service = MockArchiveService(bookmarks=[])
    with pytest.raises(ValueError, match="must point to a snapshot or file"):
        await service.create_bookmark("Invalid bookmark")


@pytest.mark.asyncio
async def test_mock_create_bookmark_unique_ids():
    """Test that each bookmark gets a unique sequential ID."""
    service = MockArchiveService(bookmarks=[])
    id1 = await service.create_bookmark("First", snapshot_id="s1")
    id2 = await service.create_bookmark("Second", snapshot_id="s2")

    assert id1 == "bookmark-001"
    assert id2 == "bookmark-002"


@pytest.mark.asyncio
async def test_mock_search_bookmarks_case_insensitive():
    """Test that bookmark search is case-insensitive."""
    service = MockArchiveService(bookmarks=[])
    await service.create_bookmark("Python Docs", snapshot_id="s1")
    await service.create_bookmark("python.org", snapshot_id="s2")
    await service.create_bookmark("News", snapshot_id="s3")

    results = await service.search_bookmarks("python")
    assert len(results) == 2
    assert results[0].name == "Python Docs"
    assert results[1].name == "python.org"


@pytest.mark.asyncio
async def test_mock_search_bookmarks_empty_query_returns_all():
    """Test that empty query returns all bookmarks."""
    service = MockArchiveService(bookmarks=[])
    await service.create_bookmark("Alpha", snapshot_id="s1")
    await service.create_bookmark("Beta", snapshot_id="s2")

    results = await service.search_bookmarks("")
    assert len(results) == 2


@pytest.mark.asyncio
async def test_mock_search_bookmarks_sorted_by_name():
    """Test that search results are sorted alphabetically."""
    service = MockArchiveService(bookmarks=[])
    await service.create_bookmark("Zebra", snapshot_id="s1")
    await service.create_bookmark("Apple", snapshot_id="s2")
    await service.create_bookmark("Mango", snapshot_id="s3")

    results = await service.search_bookmarks("")
    assert [b.name for b in results] == ["Apple", "Mango", "Zebra"]


@pytest.mark.asyncio
async def test_mock_get_bookmark_info_not_found():
    """Test that getting non-existent bookmark raises FileNotFoundError."""
    service = MockArchiveService(bookmarks=[])
    with pytest.raises(FileNotFoundError, match="Bookmark not found"):
        await service.get_bookmark_info("nonexistent")


@pytest.mark.asyncio
async def test_mock_delete_bookmark():
    """Test deleting an existing bookmark."""
    service = MockArchiveService(bookmarks=[])
    bookmark_id = await service.create_bookmark("To Delete", snapshot_id="s1")

    await service.delete_bookmark(bookmark_id)

    with pytest.raises(FileNotFoundError):
        await service.get_bookmark_info(bookmark_id)


@pytest.mark.asyncio
async def test_mock_delete_bookmark_not_found():
    """Test deleting non-existent bookmark raises FileNotFoundError."""
    service = MockArchiveService(bookmarks=[])
    with pytest.raises(FileNotFoundError, match="Bookmark not found"):
        await service.delete_bookmark("nonexistent")


@pytest.mark.asyncio
async def test_mock_update_bookmark_name():
    """Test updating bookmark name."""
    service = MockArchiveService(bookmarks=[])
    bookmark_id = await service.create_bookmark("Old Name", snapshot_id="s1")

    updated = await service.update_bookmark(bookmark_id, name="New Name")

    assert updated.name == "New Name"
    assert updated.snapshot_id == "s1"

    # Verify persistence
    fetched = await service.get_bookmark_info(bookmark_id)
    assert fetched.name == "New Name"


@pytest.mark.asyncio
async def test_mock_update_bookmark_snapshot_id():
    """Test updating bookmark target to a different snapshot."""
    service = MockArchiveService(bookmarks=[])
    bookmark_id = await service.create_bookmark("Bookmark", snapshot_id="s1")

    updated = await service.update_bookmark(bookmark_id, snapshot_id="s2")

    assert updated.snapshot_id == "s2"


@pytest.mark.asyncio
async def test_mock_update_bookmark_both_targets_raises():
    """Test that updating with both snapshot_id and file_id raises ValueError."""
    service = MockArchiveService(bookmarks=[])
    bookmark_id = await service.create_bookmark("Bookmark", snapshot_id="s1")

    with pytest.raises(ValueError, match="only point to a snapshot or file"):
        await service.update_bookmark(
            bookmark_id, snapshot_id="s2", file_id="f1"
        )


@pytest.mark.asyncio
async def test_mock_update_bookmark_not_found():
    """Test updating non-existent bookmark raises FileNotFoundError."""
    service = MockArchiveService(bookmarks=[])
    with pytest.raises(FileNotFoundError):
        await service.update_bookmark("nonexistent", name="New Name")


# =============================================================================
# ArchiveService tests (using mock API)
# =============================================================================


class MockBookmarkAPI:
    """Mock WebberAPI for testing ArchiveService bookmark methods."""

    def __init__(self):
        self.bookmarks = {}
        self.next_id = 1
        self.requests = []

    async def search_bookmarks(self, *, name=None):
        self.requests.append(("search", {"name": name}))
        if name is None:
            return list(self.bookmarks.keys())
        pattern = name
        return [
            bid
            for bid, bm in self.bookmarks.items()
            if re.match(pattern, bm["name"], re.IGNORECASE)
        ]

    async def get_bookmark_info(self, bookmark_id):
        self.requests.append(("get", {"id": bookmark_id}))
        if bookmark_id not in self.bookmarks:
            raise APIError(404, '{"message":"Not found"}')
        bm = self.bookmarks[bookmark_id]
        return SimpleNamespace(**bm)

    async def create_bookmark(self, name, *, snapshot_id=None, file_id=None):
        self.requests.append(
            (
                "create",
                {"name": name, "snapshot_id": snapshot_id, "file_id": file_id},
            )
        )
        bid = f"bm-{self.next_id:03d}"
        self.next_id += 1
        self.bookmarks[bid] = {
            "id": bid,
            "name": name,
            "snapshot_id": snapshot_id,
            "file_id": file_id,
        }
        return bid

    async def delete_bookmark(self, bookmark_id):
        self.requests.append(("delete", {"id": bookmark_id}))
        if bookmark_id not in self.bookmarks:
            raise APIError(404, '{"message":"Not found"}')
        del self.bookmarks[bookmark_id]

    async def update_bookmark(
        self, bookmark_id, *, name=None, snapshot_id=None, file_id=None
    ):
        self.requests.append(
            (
                "update",
                {
                    "id": bookmark_id,
                    "name": name,
                    "snapshot_id": snapshot_id,
                    "file_id": file_id,
                },
            )
        )
        if bookmark_id not in self.bookmarks:
            raise APIError(404, '{"message":"Not found"}')
        bm = self.bookmarks[bookmark_id]
        if name is not None:
            bm["name"] = name
        if snapshot_id is not None:
            bm["snapshot_id"] = snapshot_id
        if file_id is not None:
            bm["file_id"] = file_id
        return SimpleNamespace(**bm)

    async def aclose(self):
        pass


@pytest.mark.asyncio
async def test_service_search_bookmarks_escapes_literal():
    """Test that search query is properly escaped as regex."""
    api = MockBookmarkAPI()
    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    # Add some bookmarks to the mock
    await api.create_bookmark("test.example.org/page", snapshot_id="s1")

    results = await service.search_bookmarks("test.example.org/page")

    # Verify the pattern was escaped properly
    search_calls = [r for r in api.requests if r[0] == "search"]
    assert search_calls[0][1]["name"] == "(?i)" + re.escape(
        "test.example.org/page"
    )


@pytest.mark.asyncio
async def test_service_search_bookmarks_filters_deleted():
    """Test that deleted bookmarks are filtered out from search results."""
    api = MockBookmarkAPI()

    # Manually add a bookmark that will be deleted before search
    api.bookmarks["gone"] = {
        "id": "gone",
        "name": "Gone",
        "snapshot_id": "s1",
        "file_id": None,
    }
    api.bookmarks["kept"] = {
        "id": "kept",
        "name": "Kept",
        "snapshot_id": "s2",
        "file_id": None,
    }

    # Override get_bookmark_info to 404 on the "gone" bookmark
    original_get = api.get_bookmark_info

    async def get_with_404(bookmark_id):
        if bookmark_id == "gone":
            raise APIError(404, '{"message":"Deleted"}')
        return await original_get(bookmark_id)

    api.get_bookmark_info = get_with_404

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    results = await service.search_bookmarks("")
    assert [b.id for b in results] == ["kept"]


@pytest.mark.asyncio
async def test_service_create_bookmark_with_both_targets_raises():
    """Test that creating with both snapshot_id and file_id raises ValueError."""
    api = MockBookmarkAPI()
    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="only point to a snapshot or file"):
        await service.create_bookmark(
            "Invalid", snapshot_id="s1", file_id="f1"
        )


@pytest.mark.asyncio
async def test_service_create_bookmark_success():
    """Test successful bookmark creation through service."""
    api = MockBookmarkAPI()
    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    bookmark_id = await service.create_bookmark(
        "My Bookmark", snapshot_id="s1"
    )
    assert bookmark_id.startswith("bm-")

    # Verify it was created in the mock
    assert bookmark_id in api.bookmarks


@pytest.mark.asyncio
async def test_service_get_bookmark_info():
    """Test getting bookmark info through service."""
    api = MockBookmarkAPI()
    bookmark_id = await api.create_bookmark("Test", snapshot_id="s1")

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    bookmark = await service.get_bookmark_info(bookmark_id)
    assert bookmark.id == bookmark_id
    assert bookmark.name == "Test"
    assert bookmark.snapshot_id == "s1"
    assert bookmark.file_id is None


@pytest.mark.asyncio
async def test_service_delete_bookmark():
    """Test deleting a bookmark through service."""
    api = MockBookmarkAPI()
    bookmark_id = await api.create_bookmark("To Delete", snapshot_id="s1")

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    await service.delete_bookmark(bookmark_id)

    assert bookmark_id not in api.bookmarks


@pytest.mark.asyncio
async def test_service_update_bookmark_name():
    """Test updating bookmark name through service."""
    api = MockBookmarkAPI()
    bookmark_id = await api.create_bookmark("Old Name", snapshot_id="s1")

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    updated = await service.update_bookmark(bookmark_id, name="New Name")
    assert updated.name == "New Name"


@pytest.mark.asyncio
async def test_service_update_bookmark_both_targets_raises():
    """Test that updating with both targets raises ValueError."""
    api = MockBookmarkAPI()
    bookmark_id = await api.create_bookmark("Test", snapshot_id="s1")

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="only point to a snapshot or file"):
        await service.update_bookmark(
            bookmark_id, snapshot_id="s2", file_id="f1"
        )


@pytest.mark.asyncio
async def test_service_update_bookmark_returns_updated():
    """Test that update returns the updated bookmark data."""
    api = MockBookmarkAPI()
    bookmark_id = await api.create_bookmark("Old", snapshot_id="s1")

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: api  # type: ignore[arg-type]
    )

    updated = await service.update_bookmark(bookmark_id, name="New")
    assert updated.id == bookmark_id
    assert updated.name == "New"
    assert updated.snapshot_id == "s1"


# =============================================================================
# Integration tests with real HTTP mock
# =============================================================================


class InMemoryBookmarkBackend:
    """In-memory backend for testing via HTTP mock transport."""

    def __init__(self):
        self.bookmarks = {}
        self.next_id = 1
        self.requests_log = []

    def handle(self, request):
        import json

        method = request.method
        path = request.url.path

        if method == "QUERY" and path == "/search/bookmarks":
            self.requests_log.append(
                ("QUERY", path, json.loads(request.content))
            )
            query = json.loads(request.content)
            name_pattern = query.get("name")

            results = []
            for bid, bm in self.bookmarks.items():
                if name_pattern is None or re.search(
                    name_pattern, bm["name"], re.IGNORECASE
                ):
                    results.append(bid)
            return httpx.Response(200, json=results)

        elif method == "POST" and path == "/bookmarks/create":
            self.requests_log.append(
                ("POST", path, json.loads(request.content))
            )
            data = json.loads(request.content)
            bid = f"bm-{self.next_id:03d}"
            self.next_id += 1
            self.bookmarks[bid] = data
            data["id"] = bid
            return httpx.Response(201, json=data)

        elif method == "GET" and path.startswith("/bookmarks/"):
            bid = path.split("/")[-1]
            self.requests_log.append(("GET", path, None))
            if bid not in self.bookmarks:
                return httpx.Response(404, json={"message": "Not found"})
            return httpx.Response(200, json=self.bookmarks[bid])

        elif method == "DELETE" and path.startswith("/bookmarks/"):
            bid = path.split("/")[-1]
            self.requests_log.append(("DELETE", path, None))
            if bid in self.bookmarks:
                del self.bookmarks[bid]
                return httpx.Response(202)
            return httpx.Response(404, json={"message": "Not found"})

        elif method == "POST" and path.startswith("/bookmarks/"):
            bid = path.split("/")[-1]
            self.requests_log.append(
                ("POST", path, json.loads(request.content))
            )
            if bid not in self.bookmarks:
                return httpx.Response(404, json={"message": "Not found"})
            updates = json.loads(request.content)
            bm = self.bookmarks[bid]
            if "name" in updates:
                bm["name"] = updates["name"]
            if "snapshot_id" in updates:
                bm["snapshot_id"] = updates["snapshot_id"]
            if "file_id" in updates:
                bm["file_id"] = updates["file_id"]
            return httpx.Response(200, json=bm)

        return httpx.Response(404, json={"message": "Unknown endpoint"})


@pytest.mark.asyncio
async def test_http_backend_bookmark_crud():
    """Test full CRUD cycle with HTTP transport."""
    backend = InMemoryBookmarkBackend()
    transport = httpx.MockTransport(backend.handle)

    service = ArchiveService(
        "http://example.org",
        api_factory=lambda url, **kw: WebberAPI(
            "http://example.org",
            transport=transport,
        ),
    )

    try:
        # Create
        bid = await service.create_bookmark(
            "Test Bookmark", snapshot_id="snap-1"
        )
        assert bid.startswith("bm-")

        # Search
        results = await service.search_bookmarks("test")
        assert len(results) == 1
        assert results[0].name == "Test Bookmark"

        # Get info
        info = await service.get_bookmark_info(bid)
        assert info.name == "Test Bookmark"
        assert info.snapshot_id == "snap-1"

        # Update
        updated = await service.update_bookmark(bid, name="Updated Name")
        assert updated.name == "Updated Name"

        # Delete
        await service.delete_bookmark(bid)

        # Verify deleted
        results = await service.search_bookmarks("updated")
        assert len(results) == 0
    finally:
        service.close()


@pytest.mark.asyncio
async def test_http_backend_bookmark_search_regex_escaping():
    """Test that search queries with special regex chars are escaped."""
    backend = InMemoryBookmarkBackend()
    transport = httpx.MockTransport(backend.handle)

    service = ArchiveService(
        "http://example.org",
        api_factory=lambda url, **kw: WebberAPI(
            "http://example.org",
            transport=transport,
        ),
    )

    try:
        # Create bookmark with special characters in name
        special_name = "My Bookmark (Test) [1]"
        await service.create_bookmark(special_name, snapshot_id="s1")

        # Search for literal string with special regex chars
        results = await service.search_bookmarks("(Test) [1]")
        assert len(results) == 1
    finally:
        service.close()


@pytest.mark.asyncio
async def test_http_backend_bookmark_concurrent_deletion():
    """Test that 404 errors during search are handled gracefully."""
    backend = InMemoryBookmarkBackend()

    # Add a bookmark that will be deleted mid-search
    backend.bookmarks["bm-001"] = {
        "id": "bm-001",
        "name": "Gone",
        "snapshot_id": None,
        "file_id": None,
    }
    backend.bookmarks["bm-002"] = {
        "id": "bm-002",
        "name": "Kept",
        "snapshot_id": "s1",
        "file_id": None,
    }

    # Modify the backend to delete bm-001 when get is called
    original_handle = backend.handle

    async def handle_with_deletion(request):
        if request.method == "GET" and "/bookmarks/bm-001" in request.url.path:
            if "bm-001" in backend.bookmarks:
                del backend.bookmarks["bm-001"]
        return original_handle(request)

    transport = httpx.MockTransport(handle_with_deletion)
    service = ArchiveService(
        "http://example.org",
        api_factory=lambda url, **kw: WebberAPI(
            "http://example.org",
            transport=transport,
        ),
    )

    try:
        results = await service.search_bookmarks("")
        assert len(results) == 1
        assert results[0].id == "bm-002"
    finally:
        service.close()
