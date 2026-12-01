"""UI adapter regressions at the typed API boundary."""
from types import SimpleNamespace
from threading import get_ident
import re

import httpx
import pytest
import os

from frontend.src.api import APIError, Timespec, InternalServerError, WebberAPI
from frontend.src.archive_service import ArchiveService
from frontend.src.integration_errors import error_text


@pytest.mark.asyncio
async def test_2_2_1_literal_search_skips_deleted_rows_sorts_and_runs_http_off_caller():
    caller = get_ident()
    threads = []
    class API:
        async def aclose(self):
            pass

        async def search_snapshots(self, *, url):
            threads.append(get_ident())
            assert url == "(?i)" + re.escape("example.org/a.b?[x]")
            return ["old", "gone", "new"]

        async def get_snapshot_info(self, key):
            threads.append(get_ident())
            if key == "gone":
                raise APIError(404, '{"message":"Deleted concurrently"}')
            return SimpleNamespace(id=key, url="https://example.org/a.b?[x]",
                start_time=Timespec(10, 0), end_time=Timespec(20 if key == "new" else 11, 0))
    service = ArchiveService("http://example.org", api_factory=lambda *args, **kwargs: API())
    try:
        rows = await service.search_snapshots(" example.org/a.b?[x] ")
        assert [row.id for row in rows] == ["new", "old"]
        assert all(thread != caller for thread in threads)
        assert all(row.archived_at.utcoffset() is not None for row in rows)
    finally:
        service.close()


@pytest.mark.asyncio
async def test_flask_default_error_gets_a_plain_generic_message():
    transport = httpx.MockTransport(lambda request: httpx.Response(
        500, headers={"Content-Type": "text/html"},
        text="<html><h1>Internal Server Error</h1></html>",
    ))
    service = ArchiveService(
        "http://example.org",
        api_factory=lambda *args, **kwargs: WebberAPI(
            *args, **kwargs, transport=transport,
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
@pytest.mark.parametrize("crawl", [None, {"enable": True, "depth": 3, "top_level_only": False}])
async def test_4_6_1_crawl_options_reach_shared_api_request(crawl):
    import json
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(201, json={"id": "saved"})

    service = ArchiveService(
        "http://example.org",
        api_factory=lambda *args, **kwargs: WebberAPI(
            *args, **kwargs, transport=httpx.MockTransport(respond),
        ),
    )
    try:
        assert await service.create_snapshot("https://example.org/", crawl=crawl) == "saved"
        expected = {"url": "https://example.org/", "request_options": {"method": "GET", "headers": {}}}
        if crawl is not None:
            expected["crawl"] = crawl
        assert requests == [expected]
    finally:
        service.close()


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
