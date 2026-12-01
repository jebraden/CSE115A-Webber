"""UI adapter regressions at the typed API boundary."""

from types import SimpleNamespace
import re

import httpx
import pytest
import os

from frontend.src.api import (
    APIError,
    BadResponseError,
    Timespec,
    InternalServerError,
    WebberAPI,
    FileRequestInformation,
    FileResponseInformation,
    GetFileResponse,
)
from frontend.src.archive_service import (
    ArchiveService,
    ArchiveDocument,
    FileInfo,
    InvalidArchiveResponse,
)
from frontend.src.integration_errors import error_text


@pytest.mark.asyncio
async def test_2_2_1_literal_search_skips_deleted_rows_and_sorts():
    class API:
        async def search_snapshots(self, *, url):
            assert url == "(?i)" + re.escape("example.org/a.b?[x]")
            return ["old", "gone", "new"]

        async def get_snapshot_info(self, key):
            if key == "gone":
                raise APIError(404, '{"message":"Deleted concurrently"}')
            return SimpleNamespace(
                id=key,
                url="https://example.org/a.b?[x]",
                start_time=Timespec(10, 0),
                end_time=Timespec(20 if key == "new" else 11, 0),
            )

        async def aclose(self):
            pass

    service = ArchiveService("http://example.org", api_factory=lambda url, **kw: API())  # type: ignore[arg-type]
    rows = await service.search_snapshots(" example.org/a.b?[x] ")
    assert [row.id for row in rows] == ["new", "old"]
    assert all(row.archived_at.utcoffset() is not None for row in rows)


@pytest.mark.asyncio
async def test_flask_default_error_gets_a_plain_generic_message():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            500,
            headers={"Content-Type": "text/html"},
            text="<html><h1>Internal Server Error</h1></html>",
        )
    )
    service = ArchiveService(
        "http://example.org",
        api_factory=lambda url, **kw: WebberAPI(
            "http://example.org",
            transport=transport,
        ),
    )
    try:
        with pytest.raises(InternalServerError) as failure:
            await service.create_snapshot("https://example.org")
        assert failure.value.code == 500
        assert error_text(failure.value) == (
            "Could not complete the request. Check your archives before retrying."
        )
    finally:
        service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "crawl", [None, {"enable": True, "depth": 3, "top_level_only": False}]
)
async def test_4_6_1_crawl_options_reach_shared_api_request(crawl):
    import json

    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(201, json={"id": "saved"})

    service = ArchiveService(
        "http://example.org",
        api_factory=lambda url, **kw: WebberAPI(
            "http://example.org",
            transport=httpx.MockTransport(respond),
        ),
    )
    try:
        assert (
            await service.create_snapshot("https://example.org/", crawl=crawl)
            == "saved"
        )
        expected = {
            "url": "https://example.org/",
            "request_options": {"method": "GET", "headers": {}},
        }
        if crawl is not None:
            expected["crawl"] = crawl
        assert requests == [expected]
    finally:
        service.close()


@pytest.mark.asyncio
async def test_get_snapshot_by_id_success():
    class API:
        async def get_snapshot_info(self, key):
            return SimpleNamespace(
                id=key,
                url="https://example.org/page",
                start_time=Timespec(10, 0),
                end_time=Timespec(20, 500000000),
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    snapshot = await service.get_snapshot_by_id("snap-123")
    assert snapshot.id == "snap-123"
    assert snapshot.url == "https://example.org/page"
    assert snapshot.archived_at.timestamp() == 20.5


@pytest.mark.asyncio
async def test_get_snapshot_by_id_uses_start_time_when_end_time_is_none():
    class API:
        async def get_snapshot_info(self, key):
            return SimpleNamespace(
                id=key,
                url="https://example.org/page",
                start_time=Timespec(10, 0),
                end_time=None,
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    snapshot = await service.get_snapshot_by_id("snap-456")
    assert snapshot.id == "snap-456"
    assert snapshot.archived_at.timestamp() == 10.0


@pytest.mark.asyncio
async def test_get_snapshot_by_id_invalid_response():
    class API:
        async def get_snapshot_info(self, key):
            return SimpleNamespace(
                id=key,
                url="https://example.org/page",
                start_time=None,
                end_time=None,
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    with pytest.raises(InvalidArchiveResponse):
        await service.get_snapshot_by_id("snap-789")


@pytest.mark.asyncio
async def test_get_file_info_success():
    class API:
        async def get_file_info(self, key):
            return SimpleNamespace(
                id=key,
                snapshot="snap-123",
                url="/data/snap-123/page.html",
                path="/page.html",
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    file_info = await service.get_file_info("file-456")
    assert file_info.id == "file-456"
    assert file_info.snapshot_id == "snap-123"
    assert file_info.url == "/data/snap-123/page.html"
    assert file_info.filename == "page.html"


@pytest.mark.asyncio
async def test_get_file_info_uses_file_id_when_path_has_no_filename():
    class API:
        async def get_file_info(self, key):
            return SimpleNamespace(
                id=key,
                snapshot="snap-123",
                url="/data/snap-123/",
                path="/",
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    file_info = await service.get_file_info("file-789")
    assert file_info.id == "file-789"
    assert file_info.filename == "file-789"


@pytest.mark.asyncio
async def test_load_file_success():
    class API:
        async def get_file_info(self, key):
            return SimpleNamespace(
                id=key,
                url="/data/snap-123/page.html",
            )

        async def get_file_data(self, key):
            return httpx.Response(
                200,
                content=b"<html>file content</html>",
                headers={"Content-Type": "text/html"},
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    doc = await service.load_file("file-123")
    assert doc.source == "<html>file content</html>"
    assert doc.url == "http://example.org/data/snap-123/page.html"


@pytest.mark.asyncio
async def test_load_file_error_on_non_200():
    class API:
        async def get_file_info(self, key):
            return SimpleNamespace(
                id=key,
                url="/data/snap-123/page.html",
            )

        async def get_file_data(self, key):
            return httpx.Response(404, content=b"Not found")

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    with pytest.raises(APIError) as exc_info:
        await service.load_file("file-123")
    assert exc_info.value.code == 404


@pytest.mark.asyncio
async def test_list_files_success():
    class API:
        async def get_snapshot_info(self, key):
            return SimpleNamespace(
                id=key,
                files=["file-1", "file-2", "file-3"],
            )

        async def get_file_info(self, file_id):
            return SimpleNamespace(
                id=file_id,
                snapshot="snap-123",
                url=f"/data/snap-123/{file_id}.html",
                path=f"/{file_id}.html",
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    files = await service.list_files("snap-123")
    assert len(files) == 3
    assert files[0].id == "file-1"
    assert files[0].filename == "file-1.html"
    assert files[1].id == "file-2"
    assert files[2].id == "file-3"


@pytest.mark.asyncio
async def test_list_files_empty():
    class API:
        async def get_snapshot_info(self, key):
            return SimpleNamespace(
                id=key,
                files=[],
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    files = await service.list_files("snap-456")
    assert len(files) == 0


@pytest.mark.asyncio
async def test_list_files_uses_file_id_when_path_is_root():
    class API:
        async def get_snapshot_info(self, key):
            return SimpleNamespace(
                id=key,
                files=["file-root"],
            )

        async def get_file_info(self, file_id):
            return SimpleNamespace(
                id=file_id,
                snapshot="snap-123",
                url="/data/snap-123/",
                path="/",
            )

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    files = await service.list_files("snap-123")
    assert len(files) == 1
    assert files[0].filename == "file-root"


@pytest.mark.asyncio
async def test_get_snapshot_by_id_error_propagation():
    class API:
        async def get_snapshot_info(self, key):
            raise APIError(404, '{"message":"Not found"}')

        async def aclose(self):
            pass

    service = ArchiveService(
        "http://example.org", api_factory=lambda url, **kw: API()  # type: ignore[arg-type]
    )
    with pytest.raises(APIError) as exc_info:
        await service.get_snapshot_by_id("nonexistent")
    assert exc_info.value.code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("options", ["ALL", "snap-1"])
async def test_export_archive(options, tmp_path):
    requests = []
    filename = "archive.zip"
    file_dat = b"data"

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            headers={
                "Content-Disposition": f"attachment; filename={filename}"
            },
            content=file_dat
        )

    service = ArchiveService(
        "http://example.org",
        api_factory=lambda *args, **kwargs: WebberAPI(
            *args,
            **kwargs,
            transport=httpx.MockTransport(respond),
        ),
    )
    try:
        result = await service.export_archive(
            options,
            str(tmp_path)
        )

        expected_path = os.path.join(str(tmp_path), filename)

        assert result == expected_path
        assert os.path.isfile(expected_path)

        with open(expected_path, "rb") as exported:
            assert exported.read() == file_dat

        assert len(requests) == 1
    finally:
        service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("first_status", [404, 500])
async def test_4_6_2_cancel_retries_only_before_job_is_registered(first_status):
    import json
    from uuid import UUID

    requests = []

    def respond(request):
        if request.url.path == "/snapshots/create":
            requests.append(json.loads(request.content)["job_id"])
            return httpx.Response(201, json={"id": "saved"})
        assert request.method == "POST"
        job_id = requests[0]
        assert str(UUID(job_id)) == job_id
        assert request.url.path == f"/snapshots/jobs/{job_id}/cancel"
        requests.append(request.url.path)
        status = first_status if len(requests) == 2 else 202
        return httpx.Response(status, json={"message": "Not ready"})

    service = ArchiveService(
        "http://example.org",
        api_factory=lambda *args, **kwargs: WebberAPI(
            *args, **kwargs, transport=httpx.MockTransport(respond),
        ),
    )
    try:
        capture = service.start_archive("https://example.org/")
        assert await capture.result() == "saved"
        if first_status == 404:
            assert await capture.cancel() is True
            assert len(requests) == 3
        else:
            with pytest.raises(InternalServerError):
                await capture.cancel()
            assert len(requests) == 2
    finally:
        service.close()
