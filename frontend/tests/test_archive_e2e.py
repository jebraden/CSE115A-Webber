"""Opt-in real Playwright capture, SQLite, HTTP, central UI and Chromium.

Run all browser interactions on one continuous QtAsyncio loop, as the actual
entrypoint does. Exiting/re-entering QApplication between assertions tears down
WebEngine internals on Linux, even when the widgets have not been closed.
"""

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import sqlite3
from threading import Event, Thread
import time

import pytest
import PySide6.QtAsyncio as QtAsyncio
from PySide6.QtCore import QSettings, QTimer, QUrl
from PySide6.QtWidgets import QApplication

from frontend.src.archive_service import ArchiveService
from frontend.src.main_window import MainWindow
from frontend.src.backend import WebberBackend, Ready


@pytest.mark.skipif(
    os.environ.get("WEBBER_RUN_ARCHIVE_E2E") != "1",
    reason="Opt-in real browser integration",
)
def test_4_6_2_cancel_capture_then_save_and_reopen_offline(tmp_path, monkeypatch):
    # Override fixed module paths only in the test's backend subprocess.
    # Production continues to use the team's ~/.webber constants.
    build_arguments = WebberBackend.build_arguments
    archive_dir = str(tmp_path / "archives")
    bootstrap = (
        "from backend.src import app, request_manager; "
        "from backend.src.scraping import scraper; "
        f"app.BASE_DIR = request_manager.BASE_DIR = scraper.BASE_DIR = {archive_dir!r}; "
        f"app.DB_PATH = request_manager.DB_PATH = scraper.DB_PATH = {archive_dir + '/archive.db'!r}; "
        # Use an isolated loopback fixture; the public-suffix matcher expects a real domain.
        "from urllib.parse import urlsplit; "
        "scraper.PageScraper._apply_hyperlink_rules = "
        "lambda self, url: urlsplit(url).netloc == urlsplit(self.snapshot_url).netloc; "
        "app.main()"
    )

    def isolated_arguments(self):
        args = build_arguments(self)
        return [args[0], "-c", bootstrap, *args[3:]]

    monkeypatch.setattr(WebberBackend, "build_arguments", isolated_arguments)
    source = b"""<!doctype html><html><head><link rel="stylesheet" href="/style.css"></head>
        <body><h1 id="title">Integration Archive</h1><img id="picture" src="/picture.svg"></body></html>"""
    assets = {
        "/page.html": ("text/html", source),
        "/style.css": ("text/css", b"#title {color: rgb(23,89,121)}"),
        "/picture.svg": (
            "image/svg+xml",
            b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" fill="green"/></svg>',
        ),
    }

    assets["/recursive.html"] = (
        "text/html", b'<a href="/child-a.html">A</a><a href="/child-b.html">B</a>'
    )
    for path in ("/slow.html", "/child-a.html", "/child-b.html"):
        assets[path] = ("text/html", b"<p>Cancellation fixture</p>")

    pending_response = Event()
    release_response = Event()
    child_requests = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/child-"):
                child_requests.append(self.path)
            if self.path == "/slow.html" or (
                self.path.startswith("/child-") and len(child_requests) == 2
            ):
                pending_response.set()
                if not release_response.wait(20):
                    return

            content_type, body = assets.get(
                self.path, ("text/plain", b"Not found")
            )
            self.send_response(200 if self.path in assets else 404)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass  # Cancellation may close the browser socket first.

        def log_message(self, *args):
            pass

    app = QApplication.instance() or QApplication([])
    quit_on_close = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)

    async def scenario():
        origin = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        thread = Thread(target=origin.serve_forever, daemon=True)
        thread.start()
        origin_url = f"http://127.0.0.1:{origin.server_port}/page.html"
        async with WebberBackend(False) as result:
            assert isinstance(result, Ready)
            backend = result.backend
            service = ArchiveService(backend.base_url)
            window = MainWindow(
                service,
                debounce_ms=10,
                settings=QSettings(
                    str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
                ),
            )
            window.show()

            async def until(predicate, timeout=15):
                deadline = time.monotonic() + timeout
                while not predicate():
                    if time.monotonic() >= deadline:
                        raise AssertionError(
                            "Integration timed out: "
                            + window.ui.captureStatus.text()
                            + " / "
                            + window.statusBar().currentMessage()
                        )
                    await asyncio.sleep(0.01)

            async def javascript(script):
                values = []
                window.viewer.page().runJavaScript(
                    script, lambda value: values.append(value)
                )
                await until(lambda: bool(values))
                return values[0]

            ticks = []
            heartbeat = QTimer()
            heartbeat.timeout.connect(lambda: ticks.append(1))
            heartbeat.start(10)
            try:
                await until(lambda: window._search_request is None)
                assert not window.retry_search_button.isVisible()
                assert window.ui.snapshotList.count() == 0
                window.ui.urlInput.setText("ucsc.edu")
                window.request_capture()
                await until(lambda: window._capture_request is None)
                assert "http" in window.ui.captureStatus.text()
                assert window.ui.urlInput.text() == "ucsc.edu"
                window.ui.savePageButton.setChecked(True)
                for recursive, path in ((False, "/slow.html"), (True, "/recursive.html")):
                    pending_response.clear()
                    release_response.clear()
                    url = f"http://127.0.0.1:{origin.server_port}{path}"
                    window.ui.urlInput.setText(url)
                    window.ui.crawlEnabledCheck.setChecked(recursive)
                    window.request_capture()
                    await until(pending_response.is_set)
                    if recursive:
                        assert len(child_requests) == 2
                        await until(lambda: list((tmp_path / "archives").rglob("child-*.html")))
                    window.ui.cancelCaptureButton.click()
                    assert window.ui.captureStatus.text() == "Cancelling…"
                    await until(lambda: window._capture_request is None, timeout=8)
                    assert window.ui.captureStatus.text().startswith("Cancelled.")
                    assert window.ui.urlInput.text() == url
                    assert window.ui.crawlEnabledCheck.isChecked() == recursive
                    assert window.ui.captureButton.isEnabled()
                    assert window.ui.savePageButton.isChecked()
                    with sqlite3.connect(tmp_path / "archives/archive.db") as db:
                        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 0
                        assert db.execute("SELECT count(*) FROM files").fetchone()[0] == 0
                    assert not any(path.is_dir() for path in (tmp_path / "archives").iterdir())
                    release_response.set()

                # A successful archive after both cancellations proves capture can continue after cleanup.
                window.ui.crawlEnabledCheck.setChecked(False)
                window.ui.urlInput.setText(origin_url)
                before = len(ticks)
                window.request_capture()
                await until(lambda: window._capture_request is None, timeout=90)
                assert "Page saved" in window.ui.captureStatus.text()
                assert len(ticks) - before > 20
                await until(lambda: window.ui.snapshotList.count() == 1)
                with sqlite3.connect(tmp_path / "archives/archive.db") as db:
                    assert (
                        db.execute(
                            "SELECT count(*) FROM snapshots"
                        ).fetchone()[0]
                        == 1
                    )
                    assert (
                        db.execute("SELECT count(*) FROM files").fetchone()[0]
                        >= 3
                    )
                # The original server is unavailable for all subsequent viewing.
                await asyncio.to_thread(origin.shutdown)
                origin.server_close()
                thread.join(3)
                window.ui.searchInput.setText("PAGE.HTML")
                await until(
                    lambda: window._search_request is None
                    and not window._debounce.isActive()
                )
                assert window.ui.snapshotList.count() == 1
                window.ui.snapshotList.setCurrentRow(0)
                viewer = window.viewer
                page_loads = []
                viewer.loadFinished.connect(
                    lambda ok: page_loads.append((viewer.url(), ok))
                )
                await until(
                    lambda: window._snapshot is not None
                    and window._tabs[window._snapshot.id]["available"]
                )
                document = window._tabs[window._snapshot.id]["document"]
                await until(lambda: (QUrl(document.url), True) in page_loads)
                deadline = time.monotonic() + 15
                while (
                    await javascript(
                        'document.querySelector("#picture")?.naturalWidth || 0'
                    )
                    != 64
                ):
                    assert time.monotonic() < deadline
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.01)
                assert (
                    await javascript(
                        'document.querySelector("#title").textContent'
                    )
                    == "Integration Archive"
                )
                assert (
                    await javascript(
                        'getComputedStyle(document.querySelector("#title")).color'
                    )
                    == "rgb(23, 89, 121)"
                )
                window.ui.rawButton.click()
                assert (
                    window.ui.rawHtml.toPlainText()
                    == window._tabs[window._snapshot.id]["document"].source
                )
                assert "Integration Archive" in window.ui.rawHtml.toPlainText()
                window.open_in_window(window._snapshot)
                assert len(window._windows) == 1
                screenshot = os.environ.get("WEBBER_E2E_SCREENSHOT")
                if screenshot:
                    window.ui.pageButton.click()
                    window.ui.savePageButton.setChecked(False)
                    await asyncio.sleep(0.3)
                    assert window.grab().save(screenshot)
            finally:
                release_response.set()
                heartbeat.stop()
                window.close()
                await asyncio.sleep(
                    0
                )  # deliver cancelled UI tasks before loop shutdown
        assert not backend.running
        async with WebberBackend(False) as result:
            assert isinstance(result, Ready)
            restarted = result.backend
            persisted = ArchiveService(restarted.base_url)
            try:
                snapshots = await persisted.search_snapshots("page.html")
                assert len(snapshots) == 1
                document = await persisted.load_archive(snapshots[0])
                assert "Integration Archive" in document.source
            finally:
                persisted.close()

    failures = []
    completed = []

    async def run_scenario():
        try:
            await scenario()
        except BaseException as error:
            failures.append(error)
        finally:
            completed.append(True)
            QTimer.singleShot(0, app.quit)

    try:
        # Match the production entrypoint: enter QApplication exactly once.
        QtAsyncio.run(run_scenario())
        assert completed, "Application exited before the scenario finished"
        if failures:
            raise failures[0]
    finally:
        app.setQuitOnLastWindowClosed(quit_on_close)
