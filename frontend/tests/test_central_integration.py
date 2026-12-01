"""The central shell owns GUI state; coroutines use QtAsyncio and blocking I/O stays off the GUI."""

import asyncio
from datetime import datetime, timezone
from threading import Event, get_ident

import pytest
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication

from frontend.src import main_window
from frontend.src.archive_service import (
    MockArchiveService,
    Snapshot,
    ArchiveDocument,
)
from types import SimpleNamespace as CreatedSnapshot
from frontend.src.api import BadRequestError
from .test_main_window import ViewerDouble
from .async_support import until


def test_stopped_backend_message_gives_a_recovery_action():
    from frontend.src.integration_errors import error_text
    from frontend.src.backend import BackendUnavailable

    assert "Restart Webber" in error_text(BackendUnavailable())


@pytest.fixture
def windows(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    created = []

    def make(service, *, create_snapshot=None, cancel_archive=None, **kwargs):
        if create_snapshot is not None:

            async def unavailable():
                return False

            def start_archive(url, **options):
                return CreatedSnapshot(
                    result=lambda: create_snapshot(url, **options),
                    cancel=cancel_archive or unavailable,
                )

            service.start_archive = start_archive
        window = main_window.MainWindow(
            service,
            debounce_ms=10,
            settings=QSettings(
                str(tmp_path / f"{len(created)}.ini"),
                QSettings.Format.IniFormat,
            ),
            **kwargs,
        )
        created.append(window)
        window.show()
        return window

    yield app, make
    for window in created:
        window.close()
    app.processEvents()


def test_capture_error_keeps_input_and_retry_refreshes_real_service(windows):
    app, make = windows
    service = MockArchiveService([])
    calls = []

    async def create(url):
        calls.append((url, get_ident()))
        await asyncio.sleep(0.03)
        if url == "ucsc.edu":
            raise BadRequestError('{"message":"Include https:// in the URL"}')
        service._snapshots = (
            Snapshot("saved", url, datetime.now(timezone.utc)),
        )
        return CreatedSnapshot(id="saved")

    window = make(service, create_snapshot=create)
    until(app, lambda: window._search_request is None)
    window.ui.urlInput.setText("ucsc.edu")
    window.request_capture()
    window.request_capture()
    until(app, lambda: window._capture_request is None)
    assert len(calls) == 1
    assert window.ui.urlInput.text() == "ucsc.edu"
    assert "Include https://" in window.ui.captureStatus.text()
    window.ui.urlInput.setText("https://www.ucsc.edu/")
    window.request_capture()
    until(app, lambda: window.ui.snapshotList.count() == 1)
    assert "Page saved" in window.ui.captureStatus.text()
    assert not window.ui.captureButton.isEnabled()
    assert all(
        thread == get_ident() for _, thread in calls
    )  # coroutines resume on the GUI loop


def test_stale_search_cannot_replace_newer_query_and_keeps_gui_alive(windows):
    app, make = windows
    started, release = Event(), Event()

    class SlowService(MockArchiveService):
        async def search_snapshots(self, query):
            if query == "old":
                started.set()
                assert release.wait(3)
            return await super().search_snapshots(query)

    window = make(SlowService())
    until(app, lambda: window._search_request is None)
    window.ui.searchInput.setText("old")
    until(app, started.is_set)
    ticks = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start(10)
    try:
        until(app, lambda: len(ticks) > 3)
        window.ui.searchInput.clear()
        release.set()
        until(
            app,
            lambda: window.ui.snapshotList.count() == 4
            and window._search_request is None,
        )
        assert not window.retry_search_button.isVisible()
    finally:
        release.set()
        timer.stop()


def test_closing_a_loading_tab_discards_its_late_document(windows):
    app, make = windows
    started, release = asyncio.Event(), asyncio.Event()

    class SlowDocumentService(MockArchiveService):
        async def load_archive(self, snapshot):
            started.set()
            await release.wait()
            return ArchiveDocument("late", local_path=snapshot.local_path)

    window = make(SlowDocumentService())
    until(app, lambda: window._search_request is None)
    window.ui.snapshotList.setCurrentRow(0)
    try:
        until(app, lambda: started.is_set())
        window.close_tab(0)
        release.set()
        until(app, lambda: not window._tasks)
        assert window.tab_bar.count() == 0
        assert window._tabs == {}
        assert window.ui.rawHtml.toPlainText() == ""
    finally:
        release.set()


@pytest.mark.parametrize("result", [{}, {"id": ""}, {"id": None}])
def test_capture_does_not_report_success_without_an_id(windows, result):
    from frontend.src.integration_errors import InvalidArchiveResponse

    app, make = windows

    async def create(url):
        return result

    service = MockArchiveService([])
    window = make(service, create_snapshot=create)
    until(app, lambda: window._search_request is None)
    window.ui.urlInput.setText("https://example.org/")
    window.request_capture()
    until(app, lambda: window._capture_request is None)
    assert "Unexpected archive response" in window.ui.captureStatus.text()
    assert "Page saved" not in window.ui.captureStatus.text()
    assert window.ui.urlInput.text() == "https://example.org/"
    assert window.ui.captureButton.isEnabled()


def test_search_error_allows_an_explicit_retry(windows):
    app, make = windows

    class Service(MockArchiveService):
        failing = True

        async def search_snapshots(self, query):
            if self.failing:
                raise OSError("unavailable")
            return await super().search_snapshots(query)

    service = Service()
    window = make(service)
    until(app, lambda: window._search_request is None)
    assert window.retry_search_button.isVisible()
    assert "Could not load archives" in window.ui.archiveCount.text()
    service.failing = False
    window.retry_search_button.click()
    until(app, lambda: window.ui.snapshotList.count() == 4)
    assert not window.retry_search_button.isVisible()


def test_4_6_1_options_defaults_and_window_lifetime(windows):
    app, make = windows
    window = make(MockArchiveService([]))
    ui = window.ui
    ui.savePageButton.click()
    assert not ui.captureOptionsPanel.isVisible()
    assert not ui.crawlEnabledCheck.isChecked()
    assert ui.crawlDepthInput.value() == 1
    assert ui.crawlSameDomainCheck.isChecked()
    assert not ui.crawlDepthInput.isEnabled()
    assert not ui.crawlSameDomainCheck.isEnabled()
    ui.captureOptionsButton.click()
    assert ui.captureOptionsPanel.isVisible()
    ui.crawlEnabledCheck.setChecked(True)
    assert ui.crawlDepthInput.isEnabled()
    assert ui.crawlSameDomainCheck.isEnabled()
    assert not ui.crawlDepthDecrease.isEnabled()
    ui.crawlDepthIncrease.click()
    assert ui.crawlDepthInput.value() == 2
    assert ui.crawlDepthDecrease.isEnabled()
    ui.crawlDepthDecrease.click()
    assert ui.crawlDepthInput.value() == 1
    ui.crawlDepthInput.setValue(3)
    ui.savePageButton.click()
    ui.savePageButton.click()
    assert ui.captureOptionsPanel.isVisible()
    assert ui.crawlDepthInput.value() == 3
    fresh = make(MockArchiveService([]))
    until(app, lambda: fresh._search_request is None)
    assert not fresh.ui.captureOptionsButton.isChecked()
    assert not fresh.ui.crawlEnabledCheck.isChecked()
    assert fresh.ui.crawlDepthInput.value() == 1


def test_4_6_1_capture_options_survive_failure_and_allow_same_url_resave(
    windows,
):
    app, make = windows
    release = asyncio.Event()
    calls = []

    async def create(url, *, crawl=None):
        calls.append((url, crawl))
        await release.wait()
        if len(calls) == 1:
            raise BadRequestError('{"message":"Capture failed"}')
        return "saved"

    service = MockArchiveService([])
    window = make(service, create_snapshot=create)
    ui = window.ui
    ui.savePageButton.click()
    ui.captureOptionsButton.click()
    ui.crawlEnabledCheck.setChecked(True)
    ui.crawlDepthInput.setValue(2)
    ui.crawlSameDomainCheck.setChecked(False)
    ui.urlInput.setText("https://example.org/")
    ui.captureButton.click()
    until(app, lambda: bool(calls))
    assert not ui.crawlEnabledCheck.isEnabled()
    assert not ui.crawlDepthInput.isEnabled()
    assert not ui.crawlSameDomainCheck.isEnabled()
    assert calls == [
        (
            "https://example.org/",
            {
                "enable": True,
                "depth": 2,
                "top_level_only": False,
            },
        )
    ]
    release.set()
    until(app, lambda: window._capture_request is None)
    assert ui.captureButton.isEnabled()
    assert ui.crawlEnabledCheck.isEnabled()
    assert ui.crawlDepthInput.isEnabled()
    assert ui.urlInput.text() == "https://example.org/"
    assert ui.crawlDepthInput.value() == 2
    assert not ui.crawlSameDomainCheck.isChecked()
    assert "Capture failed" in ui.captureStatus.text()
    ui.captureButton.click()
    until(app, lambda: window._capture_request is None)
    assert len(calls) == 2
    assert calls[1] == calls[0]
    assert not ui.captureButton.isEnabled()
    ui.crawlEnabledCheck.setChecked(False)
    assert ui.captureButton.isEnabled()
    assert not ui.crawlDepthInput.isEnabled()
    ui.captureButton.click()
    until(app, lambda: window._capture_request is None)
    assert calls[-1] == ("https://example.org/", None)
    until(app, lambda: window._search_request is None)


def test_4_6_2_capture_that_finishes_before_cancel_still_shows_saved(windows):
    app, make = windows
    capture_started = asyncio.Event()
    cancel_started = asyncio.Event()
    release_cancel = asyncio.Event()

    async def create(url):
        capture_started.set()
        await cancel_started.wait()
        return "saved-first"

    async def cancel():
        cancel_started.set()
        await release_cancel.wait()
        return False

    window = make(
        MockArchiveService([]), create_snapshot=create, cancel_archive=cancel
    )
    window.ui.savePageButton.setChecked(True)
    window.ui.urlInput.setText("https://example.org/")
    window.request_capture()
    until(app, capture_started.is_set)
    window.ui.cancelCaptureButton.click()

    try:
        until(app, lambda: window._capture_request is None)
        assert cancel_started.is_set()
        assert window.ui.captureButton.text() == "Saved"
    finally:
        release_cancel.set()
    until(app, lambda: not window._tasks)
    assert (
        window.ui.captureStatus.text() == "Page saved. Snapshot: saved-first"
    )
