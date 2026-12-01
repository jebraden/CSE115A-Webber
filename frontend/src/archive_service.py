"""Adapt the shared API to the UI contract without opening the database."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit

from .api import APIError, WebberAPI
from .archive_document import ArchiveDocument
from .archive_list.service import Snapshot
from .integration_errors import InvalidArchiveResponse

import httpx
import re
import os
import re



class ArchiveCapture:
    """One save request and its matching cancellation request."""

    def __init__(self, service, url, crawl, job_id):
        self._service = service
        self._url = url
        self._crawl = crawl
        self._job_id = job_id

    async def result(self):
        return await self._service.create_snapshot(
            self._url, crawl=self._crawl, job_id=self._job_id
        )

    async def cancel(self):
        return await self._service.cancel_archive(self._job_id)


class ArchiveService:
    def __init__(self, base_url: str, *, wait_ready=None, api_factory=WebberAPI):
        self.base_url = base_url
        self.api_factory = api_factory
        self.wait_ready = wait_ready
        self._http_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="webber-http")

    def close(self):
        self._http_workers.shutdown(wait=False, cancel_futures=True)

    async def _ready(self):
        if self.wait_ready is not None:
            await self.wait_ready()

    async def _network(self, method, *args, read_timeout=150):
        await self._ready()
        # QtAsyncio implements task/executor APIs, not socket transports.
        # A bounded standard executor avoids QtAsyncio's executor wrapper,
        # which installs a Qt loop in its worker. Clients stay on a normal loop.
        def request():
            async def run():
                api = self.api_factory(
                    self.base_url, timeout=httpx.Timeout(150, connect=5, read=read_timeout), trust_env=False
                )
                try:
                    return await getattr(self, method)(api, *args)
                finally:
                    await api.aclose()
            return asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
        return await asyncio.wrap_future(self._http_workers.submit(request))

    async def search_snapshots(self, query):
        return await self._network("_search_snapshots", query)

    async def load_archive(self, snapshot):
        return await self._network("_load_archive", snapshot)

    async def _search_snapshots(self, api, query):
        # The UI promises literal, case-insensitive substrings. The backend
        # accepts a regex; escape user input before crossing that boundary.
        pattern = "(?i)" + re.escape(query.strip())
        ids = await api.search_snapshots(url=pattern)
        semaphore = asyncio.Semaphore(8)

        async def fetch(snapshot_id):
            async with semaphore:
                try:
                    value = await api.get_snapshot_info(snapshot_id)
                except APIError as error:
                    if error.code == 404:
                        return None  # Another request may have deleted it.
                    raise
            timestamp = value.end_time or value.start_time
            if timestamp is None:
                raise InvalidArchiveResponse()
            date = datetime.fromtimestamp(timestamp.sec + timestamp.nsec / 1e9, timezone.utc)
            host = urlsplit(value.url).hostname or ""
            assets = Path(__file__).parent / "archive_list" / "assets"
            icon = (assets / "ucsc.ico" if host == "ucsc.edu" or host.endswith(".ucsc.edu")
                    else assets / "python.svg" if host == "python.org" or host.endswith(".python.org")
                    else None)
            return Snapshot(value.id, value.url, date, favicon_path=icon)

        snapshots = await asyncio.gather(*(fetch(value) for value in ids))
        return sorted((value for value in snapshots if value is not None),
                      key=lambda value: (value.archived_at, value.id), reverse=True)

    def start_archive(self, url, *, crawl=None) -> ArchiveCapture:
        return ArchiveCapture(self, url, crawl, str(uuid4()))

    async def create_snapshot(self, url, *, crawl=None, job_id=None):
        """Save a URL with optional backend crawl rules and cancellation."""
        # Keep waiting for the final result while the user can still cancel.
        return await self._network(
            "_create_snapshot", url, crawl, job_id,
            read_timeout=None if job_id is not None else 150,
        )

    async def _create_snapshot(self, api, url, crawl, job_id):
        if job_id is None:
            return await api.create_snapshot(url, "GET", crawl=crawl)
        return await api.create_snapshot(url, "GET", crawl=crawl, job_id=job_id)

    async def cancel_archive(self, job_id):
        return await self._network("_cancel_archive", job_id)

    async def _cancel_archive(self, api, job_id):
        # Retry only 404 (a job ID that is not active yet). A quick Cancel
        # can reach the backend before the save has registered the job.
        async with asyncio.timeout(5):
            for _ in range(10):
                if await api.cancel_archive(job_id):
                    return True
                await asyncio.sleep(0.1)
        return False

    async def _load_archive(self, api, snapshot):
        details = await api.get_snapshot_info(snapshot.id)
        semaphore = asyncio.Semaphore(8)

        async def fetch(file_id):
            async with semaphore:
                return await api.get_file_info(file_id)

        files = await asyncio.gather(*(fetch(value) for value in details.files))
        html = [value for value in files if 200 <= value.response.code < 300 and any(
            name.lower() == "content-type" and any("text/html" in entry.lower() for entry in values)
            for name, values in value.response.headers.items())]
        if not html:
            raise FileNotFoundError("This snapshot has no saved HTML page.")
        original = urlsplit(snapshot.url)
        html.sort(key=lambda value: (
            value.host != original.hostname,
            value.path.lstrip("/") != original.path.lstrip("/"),
            ((value.request.sent_time.sec, value.request.sent_time.nsec)
             if value.request.sent_time is not None else (0, 0)),
        ))
        page = html[0]
        if not page.url.startswith("/data/" + snapshot.id + "/"):
            raise InvalidArchiveResponse()
        response = await api.get_file_data(page.id)
        if response.status_code != 200:
            raise APIError(response.status_code, response.text)
        return ArchiveDocument(response.text, url=self.base_url.rstrip("/") + page.url)

    async def export_archive(self, options: str, destination: str) -> str:
        return await self._network("_export_archive", options, destination)

    async def _export_archive(self, api, options: str, destination: str) -> str:
        # probably correct to allow errors to float up
        res = await api.export_archive(options)
        filename = res.filename
        destination = os.path.join(destination, filename)
        
        with open(destination, "wb") as exported_archive:
            exported_archive.write(res.file_dat)
        return destination
    
            
