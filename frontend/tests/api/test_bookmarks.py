import pytest
import httpx
import respx  # type: ignore[import-not-found]
import json
from typing import Any
from frontend.src.api import (
    WebberAPI,
    APIError,
    BadRequestError,
    BadResponseError,
    InternalServerError,
    BookmarkInfoResponse,
)


class Task4_5_2_TestCreateBookmark:
    @pytest.fixture
    def api(self):
        return WebberAPI("https://example.com/api")

    @pytest.mark.asyncio
    @respx.mock
    async def test_create_bookmark_success_file_id(self, api):
        respx.route(method="POST", path="/api/bookmarks/create").mock(
            return_value=httpx.Response(
                201,
                json={"id": "bookmark-123"},
            )
        )

        result = await api.create_bookmark("My Bookmark", file_id="file-123")
        assert result == "bookmark-123"

    @pytest.mark.asyncio
    @respx.mock
    async def test_create_bookmark_success_snapshot_id(self, api):
        respx.route(method="POST", path="/api/bookmarks/create").mock(
            return_value=httpx.Response(
                201,
                json={"id": "bookmark-456"},
            )
        )

        result = await api.create_bookmark(
            "Another Bookmark", snapshot_id="snapshot-456"
        )
        assert result == "bookmark-456"

    @pytest.mark.asyncio
    @respx.mock
    async def test_create_bookmark_error_500(self, api):
        respx.route(method="POST", path="/api/bookmarks/create").mock(
            return_value=httpx.Response(
                500, json={"message": "Internal error"}
            )
        )

        with pytest.raises(InternalServerError):
            await api.create_bookmark("test", file_id="file-1")

    @pytest.mark.asyncio
    @respx.mock
    async def test_create_bookmark_error_400(self, api):
        respx.route(method="POST", path="/api/bookmarks/create").mock(
            return_value=httpx.Response(400, json={"message": "Bad request"})
        )

        with pytest.raises(BadRequestError):
            await api.create_bookmark("test", file_id="file-1")

    @pytest.mark.asyncio
    @respx.mock
    async def test_create_bookmark_bad_json(self, api):
        respx.route(method="POST", path="/api/bookmarks/create").mock(
            return_value=httpx.Response(
                201,
                text="not json",
                headers={"Content-Type": "text/plain"},
            )
        )

        with pytest.raises(BadResponseError):
            await api.create_bookmark("test", file_id="file-1")

    @pytest.mark.asyncio
    @respx.mock
    async def test_create_bookmark_malformed_response(self, api):
        # Response missing "id" field
        respx.route(method="POST", path="/api/bookmarks/create").mock(
            return_value=httpx.Response(201, json={"unexpected": "data"})
        )

        with pytest.raises(BadResponseError):
            await api.create_bookmark("test", file_id="file-1")

    @pytest.mark.asyncio
    @respx.mock
    async def test_create_bookmark_id_not_string(self, api):
        # Response has id but not a string
        respx.route(method="POST", path="/api/bookmarks/create").mock(
            return_value=httpx.Response(201, json={"id": 123})
        )

        with pytest.raises(BadResponseError):
            await api.create_bookmark("test", file_id="file-1")

    @pytest.mark.asyncio
    async def test_request_serialization_file_id(self):
        """Test that the request body is properly serialized with file_id."""
        captured_request: Any = None

        def capture_request(request):
            nonlocal captured_request
            captured_request = request
            return httpx.Response(201, json={"id": "bookmark-123"})

        with respx.mock:
            respx.route(method="POST", path="/api/bookmarks/create").mock(
                side_effect=capture_request
            )

            api = WebberAPI("https://example.com/api")
            await api.create_bookmark("My Bookmark", file_id="file-123")

            # Verify the request body
            body = json.loads(captured_request.content)
            assert body["name"] == "My Bookmark"
            assert body["file_id"] == "file-123"
            assert "snapshot_id" not in body

    @pytest.mark.asyncio
    async def test_request_serialization_snapshot_id(self):
        """Test that the request body is properly serialized with snapshot_id."""
        captured_request: Any = None

        def capture_request(request):
            nonlocal captured_request
            captured_request = request
            return httpx.Response(201, json={"id": "bookmark-456"})

        with respx.mock:
            respx.route(method="POST", path="/api/bookmarks/create").mock(
                side_effect=capture_request
            )

            api = WebberAPI("https://example.com/api")
            await api.create_bookmark(
                "My Snapshot", snapshot_id="snapshot-456"
            )

            # Verify the request body
            body = json.loads(captured_request.content)
            assert body["name"] == "My Snapshot"
            assert body["snapshot_id"] == "snapshot-456"
            assert "file_id" not in body

    @pytest.mark.asyncio
    async def test_request_serialization_omits_none_values(self):
        """Test that None values are omitted from request body."""
        captured_request: Any = None

        def capture_request(request):
            nonlocal captured_request
            captured_request = request
            return httpx.Response(201, json={"id": "bookmark-789"})

        with respx.mock:
            respx.route(method="POST", path="/api/bookmarks/create").mock(
                side_effect=capture_request
            )

            api = WebberAPI("https://example.com/api")
            await api.create_bookmark(
                "Test", file_id="file-1", snapshot_id=None
            )

            body = json.loads(captured_request.content)
            assert body["name"] == "Test"
            assert body["file_id"] == "file-1"
            assert "snapshot_id" not in body


class Task4_5_2_TestSearchBookmarks:
    @pytest.fixture
    def api(self):
        return WebberAPI("https://example.com/api")

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_bookmarks_success(self, api):
        respx.route(method="QUERY", path="/api/search/bookmarks").mock(
            return_value=httpx.Response(
                200, json=["bookmark-1", "bookmark-2", "bookmark-3"]
            )
        )

        result = await api.search_bookmarks()
        assert result == ["bookmark-1", "bookmark-2", "bookmark-3"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_bookmarks_with_filters(self, api):
        respx.route(method="QUERY", path="/api/search/bookmarks").mock(
            return_value=httpx.Response(200, json=["bookmark-1"])
        )

        result = await api.search_bookmarks(
            bookmark_id="bookmark-1",
            name=".*test.*",
            snapshot_id="snapshot-1",
            file_id="file-1",
        )
        assert result == ["bookmark-1"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_bookmarks_empty_result(self, api):
        respx.route(method="QUERY", path="/api/search/bookmarks").mock(
            return_value=httpx.Response(200, json=[])
        )

        result = await api.search_bookmarks()
        assert result == []

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_bookmarks_error_500(self, api):
        respx.route(method="QUERY", path="/api/search/bookmarks").mock(
            return_value=httpx.Response(
                500, json={"message": "Internal error"}
            )
        )

        with pytest.raises(InternalServerError):
            await api.search_bookmarks()

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_bookmarks_error_400(self, api):
        respx.route(method="QUERY", path="/api/search/bookmarks").mock(
            return_value=httpx.Response(400, json={"message": "Bad request"})
        )

        with pytest.raises(BadRequestError):
            await api.search_bookmarks()

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_bookmarks_bad_json(self, api):
        respx.route(method="QUERY", path="/api/search/bookmarks").mock(
            return_value=httpx.Response(
                200, text="not json", headers={"Content-Type": "text/plain"}
            )
        )

        with pytest.raises(BadResponseError):
            await api.search_bookmarks()

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_bookmarks_not_a_list(self, api):
        respx.route(method="QUERY", path="/api/search/bookmarks").mock(
            return_value=httpx.Response(200, json={"unexpected": "data"})
        )

        with pytest.raises(BadResponseError):
            await api.search_bookmarks()

    @pytest.mark.asyncio
    async def test_request_serialization(self):
        """Test that filters are properly serialized in request body."""
        captured_request: Any = None

        def capture_request(request):
            nonlocal captured_request
            captured_request = request
            return httpx.Response(200, json=[])

        with respx.mock:
            respx.route(method="QUERY", path="/api/search/bookmarks").mock(
                side_effect=capture_request
            )

            api = WebberAPI("https://example.com/api")
            await api.search_bookmarks(
                bookmark_id="bookmark-1",
                name=".*test.*",
                snapshot_id="snapshot-1",
                file_id="file-1",
            )

            body = json.loads(captured_request.content)
            assert body["id"] == "bookmark-1"
            assert body["name"] == ".*test.*"
            assert body["snapshot_id"] == "snapshot-1"
            assert body["file_id"] == "file-1"
            # None values should be omitted
            assert "other_key" not in body

    @pytest.mark.asyncio
    async def test_request_serialization_omits_none_values(self):
        """Test that None values are omitted from request body."""
        captured_request: Any = None

        def capture_request(request):
            nonlocal captured_request
            captured_request = request
            return httpx.Response(200, json=[])

        with respx.mock:
            respx.route(method="QUERY", path="/api/search/bookmarks").mock(
                side_effect=capture_request
            )

            api = WebberAPI("https://example.com/api")
            await api.search_bookmarks(
                bookmark_id="bookmark-1",
                name=None,
                snapshot_id=None,
                file_id=None,
            )

            body = json.loads(captured_request.content)
            assert body["id"] == "bookmark-1"
            assert "name" not in body
            assert "snapshot_id" not in body
            assert "file_id" not in body


class Task4_5_2_TestDeleteBookmark:
    @pytest.fixture
    def api(self):
        return WebberAPI("https://example.com/api")

    @pytest.mark.asyncio
    @respx.mock
    async def test_delete_bookmark_success(self, api):
        respx.route(method="DELETE", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(202)
        )

        await api.delete_bookmark("bookmark-123")  # Should not raise

    @pytest.mark.asyncio
    @respx.mock
    async def test_delete_bookmark_error_500(self, api):
        respx.route(method="DELETE", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                500, json={"message": "Internal error"}
            )
        )

        with pytest.raises(InternalServerError):
            await api.delete_bookmark("bookmark-123")

    @pytest.mark.asyncio
    @respx.mock
    async def test_delete_bookmark_error_400(self, api):
        respx.route(method="DELETE", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(400, json={"message": "Bad request"})
        )

        with pytest.raises(BadRequestError):
            await api.delete_bookmark("bookmark-123")

    @pytest.mark.asyncio
    @respx.mock
    async def test_delete_bookmark_wrong_status(self, api):
        # Should expect 202, but gets 200
        respx.route(method="DELETE", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(200)
        )

        with pytest.raises(Exception):
            await api.delete_bookmark("bookmark-123")

    @pytest.mark.asyncio
    async def test_id_url_encoding(self):
        """Test that special characters in ID are URL-encoded."""
        captured_url: Any = None

        def capture_request(request):
            nonlocal captured_url
            captured_url = str(request.url)
            return httpx.Response(202)

        with respx.mock:
            respx.route(method="DELETE").mock(side_effect=capture_request)

            api = WebberAPI("https://example.com/api")
            await api.delete_bookmark("bookmark/with/slashes")

            assert "bookmark%2Fwith%2Fslashes" in captured_url


class Task4_5_2_TestGetBookmarkInfo:
    @pytest.fixture
    def api(self):
        return WebberAPI("https://example.com/api")

    @pytest.mark.asyncio
    @respx.mock
    async def test_get_bookmark_info_success_snapshot(self, api):
        respx.route(method="GET", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "My Snapshot Bookmark",
                    "snapshot_id": "snapshot-456",
                },
            )
        )

        result = await api.get_bookmark_info("bookmark-123")
        assert result.id == "bookmark-123"
        assert result.name == "My Snapshot Bookmark"
        assert result.snapshot_id == "snapshot-456"
        assert result.file_id is None

    @pytest.mark.asyncio
    @respx.mock
    async def test_get_bookmark_info_success_file(self, api):
        respx.route(method="GET", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "My File Bookmark",
                    "file_id": "file-789",
                },
            )
        )

        result = await api.get_bookmark_info("bookmark-123")
        assert result.id == "bookmark-123"
        assert result.name == "My File Bookmark"
        assert result.file_id == "file-789"
        assert result.snapshot_id is None

    @pytest.mark.asyncio
    @respx.mock
    async def test_get_bookmark_info_error_500(self, api):
        respx.route(method="GET", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                500, json={"message": "Internal error"}
            )
        )

        with pytest.raises(InternalServerError):
            await api.get_bookmark_info("bookmark-123")

    @pytest.mark.asyncio
    @respx.mock
    async def test_get_bookmark_info_error_404(self, api):
        respx.route(method="GET", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(404, json={})
        )

        with pytest.raises(APIError):
            await api.get_bookmark_info("bookmark-123")

    @pytest.mark.asyncio
    @respx.mock
    async def test_get_bookmark_info_bad_json(self, api):
        respx.route(method="GET", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                200, text="not json", headers={"Content-Type": "text/plain"}
            )
        )

        with pytest.raises(BadResponseError):
            await api.get_bookmark_info("bookmark-123")

    @pytest.mark.asyncio
    @respx.mock
    async def test_get_bookmark_info_malformed_response(self, api):
        # Missing required fields
        respx.route(method="GET", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(200, json={"unexpected": "data"})
        )

        with pytest.raises(BadResponseError):
            await api.get_bookmark_info("bookmark-123")

    @pytest.mark.asyncio
    async def test_id_url_encoding(self):
        """Test that special characters in ID are URL-encoded."""
        captured_url: Any = None

        def capture_request(request):
            nonlocal captured_url
            captured_url = str(request.url)
            return httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "Test",
                    "snapshot_id": "snap-1",
                },
            )

        with respx.mock:
            respx.route(method="GET").mock(side_effect=capture_request)

            api = WebberAPI("https://example.com/api")
            await api.get_bookmark_info("bookmark/with/slashes")

            assert "bookmark%2Fwith%2Fslashes" in captured_url


class Task4_5_2_TestUpdateBookmark:
    @pytest.fixture
    def api(self):
        return WebberAPI("https://example.com/api")

    @pytest.mark.asyncio
    @respx.mock
    async def test_update_bookmark_name(self, api):
        respx.route(method="POST", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "Updated Name",
                    "file_id": "file-123",
                },
            )
        )

        result = await api.update_bookmark("bookmark-123", name="Updated Name")
        assert result.id == "bookmark-123"
        assert result.name == "Updated Name"
        assert result.file_id == "file-123"

    @pytest.mark.asyncio
    @respx.mock
    async def test_update_bookmark_snapshot_id(self, api):
        respx.route(method="POST", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "My Bookmark",
                    "snapshot_id": "snapshot-456",
                },
            )
        )

        result = await api.update_bookmark(
            "bookmark-123", snapshot_id="snapshot-456"
        )
        assert result.id == "bookmark-123"
        assert result.snapshot_id == "snapshot-456"
        assert result.file_id is None

    @pytest.mark.asyncio
    @respx.mock
    async def test_update_bookmark_file_id(self, api):
        respx.route(method="POST", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "My Bookmark",
                    "file_id": "file-789",
                },
            )
        )

        result = await api.update_bookmark("bookmark-123", file_id="file-789")
        assert result.id == "bookmark-123"
        assert result.file_id == "file-789"
        assert result.snapshot_id is None

    @pytest.mark.asyncio
    @respx.mock
    async def test_update_bookmark_error_500(self, api):
        respx.route(method="POST", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                500, json={"message": "Internal error"}
            )
        )

        with pytest.raises(InternalServerError):
            await api.update_bookmark("bookmark-123", name="New Name")

    @pytest.mark.asyncio
    @respx.mock
    async def test_update_bookmark_error_400(self, api):
        respx.route(method="POST", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(400, json={"message": "Bad request"})
        )

        with pytest.raises(BadRequestError):
            await api.update_bookmark("bookmark-123", name="New Name")

    @pytest.mark.asyncio
    @respx.mock
    async def test_update_bookmark_bad_json(self, api):
        respx.route(method="POST", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(
                200, text="not json", headers={"Content-Type": "text/plain"}
            )
        )

        with pytest.raises(BadResponseError):
            await api.update_bookmark("bookmark-123", name="New Name")

    @pytest.mark.asyncio
    @respx.mock
    async def test_update_bookmark_malformed_response(self, api):
        # Missing required fields
        respx.route(method="POST", path="/api/bookmarks/bookmark-123").mock(
            return_value=httpx.Response(200, json={"unexpected": "data"})
        )

        with pytest.raises(BadResponseError):
            await api.update_bookmark("bookmark-123", name="New Name")

    @pytest.mark.asyncio
    async def test_request_serialization(self):
        """Test that update fields are properly serialized in request body."""
        captured_request: Any = None

        def capture_request(request):
            nonlocal captured_request
            captured_request = request
            return httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "Updated",
                    "file_id": "file-1",
                },
            )

        with respx.mock:
            respx.route(
                method="POST", path="/api/bookmarks/bookmark-123"
            ).mock(side_effect=capture_request)

            api = WebberAPI("https://example.com/api")
            await api.update_bookmark(
                "bookmark-123",
                name="Updated",
                snapshot_id=None,
                file_id="file-1",
            )

            body = json.loads(captured_request.content)
            assert body["name"] == "Updated"
            assert body["file_id"] == "file-1"
            assert "snapshot_id" not in body

    @pytest.mark.asyncio
    async def test_request_serialization_omits_none_values(self):
        """Test that None values are omitted from request body."""
        captured_request: Any = None

        def capture_request(request):
            nonlocal captured_request
            captured_request = request
            return httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "Test",
                    "snapshot_id": "snap-1",
                },
            )

        with respx.mock:
            respx.route(
                method="POST", path="/api/bookmarks/bookmark-123"
            ).mock(side_effect=capture_request)

            api = WebberAPI("https://example.com/api")
            await api.update_bookmark(
                "bookmark-123",
                name=None,
                snapshot_id="snap-1",
                file_id=None,
            )

            body = json.loads(captured_request.content)
            assert body["snapshot_id"] == "snap-1"
            assert "name" not in body
            assert "file_id" not in body

    @pytest.mark.asyncio
    async def test_id_url_encoding(self):
        """Test that special characters in ID are URL-encoded."""
        captured_url: Any = None

        def capture_request(request):
            nonlocal captured_url
            captured_url = str(request.url)
            return httpx.Response(
                200,
                json={
                    "id": "bookmark-123",
                    "name": "Updated",
                    "file_id": "file-1",
                },
            )

        with respx.mock:
            respx.route(method="POST").mock(side_effect=capture_request)

            api = WebberAPI("https://example.com/api")
            await api.update_bookmark("bookmark/with/slashes", name="New")

            assert "bookmark%2Fwith%2Fslashes" in captured_url
