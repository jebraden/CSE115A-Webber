"""UI adapter regressions at the typed API boundary."""

from types import SimpleNamespace
import re

import httpx
import pytest

from frontend.src.api import APIError, Timespec, InternalServerError, WebberAPI
from frontend.src.archive_service import ArchiveService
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
