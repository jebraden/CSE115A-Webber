"""Central-shell interaction tests; Chromium itself is tested by a GUI smoke run."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from frontend.src.archive_service import MockArchiveService, Snapshot, ArchiveDocument
from frontend.src import main_window
from .async_support import run, until

from unittest.mock import AsyncMock, Mock, patch


class ViewerDouble(QWidget):
    def apply_viewing_preferences(self, preferences):
        self.viewing_preferences = dict(preferences)

    def open_archive(self, path):
        self.path = path

    def setHtml(self, html):
        self.html = html

    def display_document(self, document):
        self.open_archive(str(document.local_path))


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    html = tmp_path / "page.html"
    html.write_text("<h1>Saved page</h1>")
    snapshots = [
        Snapshot(
            "valid", "https://example.org/", datetime.now(timezone.utc), html
        ),
        Snapshot(
            "missing", "https://missing.example/", datetime.now(timezone.utc)
        ),
    ]
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(
        MockArchiveService(snapshots), demo=True, settings=settings
    )
    until(app, lambda: win._search_request is None)
    yield win
    win.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def select(window, snapshot_id):
    for i, snapshot in enumerate(window._snapshots):
        if snapshot.id == snapshot_id:
            window.ui.snapshotList.setCurrentRow(i)
            until(
                QApplication.instance(),
                lambda: not window._tabs[snapshot_id].get("loading"),
            )
            return
    raise AssertionError(snapshot_id)


def test_US_2_2_T_5_navigation_embeds_statistics_panel(window):
    window.ui.statisticsButton.click()
    assert window.ui.mainStack.currentWidget() is window.ui.statisticsPage
    assert window.statistics_widget is not None
    assert window.statistics_widget.parent() is window.ui.statisticsContents
    assert (
        window.statistics_widget.stacked_content.currentWidget()
        is window.statistics_widget.init_page
    )
    window.ui.archivesButton.click()
    assert window.ui.mainStack.currentWidget() is window.ui.archivesPage


def test_selection_opens_embedded_tab_and_raw_html(window):
    select(window, "valid")
    assert window.tab_bar.count() == 1
    assert window.ui.viewerStack.currentWidget() is window.ui.webPage
    assert "<h1>Saved page</h1>" == window.ui.rawHtml.toPlainText()
    window.ui.rawButton.click()
    assert window.ui.viewerStack.currentWidget() is window.ui.rawPage
    window.ui.pageButton.click()
    assert window.ui.viewerStack.currentWidget() is window.ui.webPage


def test_missing_file_clears_previous_content(window):
    select(window, "valid")
    select(window, "missing")
    assert window.ui.viewerStack.currentWidget() is window.ui.emptyPage
    assert not window.ui.openWindowButton.isEnabled()
    assert window.ui.rawHtml.toPlainText() == ""
    assert window.viewer.html == ""


def test_search_keeps_open_tab_and_filters(window):
    select(window, "valid")
    window.ui.searchInput.setText("missing.example")
    until(QApplication.instance(), lambda: window.ui.snapshotList.count() == 1)
    assert window.ui.snapshotList.count() == 1
    assert window._snapshot.id == "valid"
    assert window.ui.openWindowButton.isEnabled()
    window.ui.searchInput.setText("no-match")
    until(QApplication.instance(), lambda: window.ui.snapshotList.count() == 0)
    assert window.ui.snapshotList.count() == 0
    assert window._snapshot.id == "valid"
    assert window.ui.viewerStack.currentWidget() is window.ui.webPage


def test_search_recovers_after_service_error(window, monkeypatch):
    service = window._service

    async def fail_search(query):
        raise RuntimeError("Test failure")

    with monkeypatch.context() as patch:
        patch.setattr(service, "search_snapshots", fail_search)
        window.ui.searchInput.setText("example")
        window.search()
        until(QApplication.instance(), lambda: window._search_request is None)
        assert window.ui.snapshotList.count() == 0
        assert window.ui.archiveCount.text() == "Could not load archives"

    window.ui.searchInput.clear()
    window.search()
    until(QApplication.instance(), lambda: window._search_request is None)
    assert window.ui.snapshotList.count() == 2


def test_empty_archive_message(window, monkeypatch):
    monkeypatch.setattr(window._service, "search_snapshots", AsyncMock(return_value=[]))
    window.search()
    until(QApplication.instance(), lambda: window._search_request is None)
    assert window.ui.snapshotList.count() == 0
    assert window.ui.emptyMessage.text() == "No archived webpages yet."


def test_popout_keeps_embedded_selection_and_reuses_window(window):
    select(window, "valid")
    selected = window._snapshot
    window.open_in_window(selected)
    popup = window._windows["valid"]
    assert popup.centralWidget().path == str(selected.local_path.resolve())
    window.open_in_window(selected)
    assert len(window._windows) == 1
    assert window._snapshot is selected
    popup.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert window._windows == {}


@pytest.mark.parametrize("destination", ["statisticsButton", "settingsButton"])
def test_save_page_is_only_available_on_archives(window, destination):
    window.show()
    ui = window.ui
    assert ui.savePageButton.isVisible()
    ui.savePageButton.click()
    assert ui.capturePanel.isVisible()

    getattr(ui, destination).click()
    assert not ui.savePageButton.isVisible()
    assert not ui.capturePanel.isVisible()

    ui.archivesButton.click()
    assert ui.savePageButton.isVisible()
    assert not ui.capturePanel.isVisible()
    ui.savePageButton.click()
    assert ui.capturePanel.isVisible()


def test_capture_emits_only_valid_urls_without_false_success(window, app):
    requests = []
    window.capture_requested.connect(requests.append)
    window.ui.urlInput.setText("bad link")
    window.ui.captureButton.click()
    assert requests == ["bad link"]
    until(app, lambda: window._capture_request is None)
    assert window.ui.captureStatus.text() == "Saving is unavailable."


def test_appearance_changes_persist_without_losing_archive(window):
    select(window, "valid")
    window.ui.rawButton.click()
    html = window.ui.rawHtml.toPlainText()
    window.ui.settingsButton.click()
    assert window.ui.mainStack.currentWidget() is window.ui.settingsPage
    window.ui.darkModeButton.click()
    assert window.theme == "dark"
    assert window.settings.value("appearance/theme") == "dark"
    assert window.ui.darkModeButton.isChecked()
    assert not window.ui.lightModeButton.isChecked()
    assert window._snapshot.id == "valid"
    assert window.ui.rawHtml.toPlainText() == html
    window.ui.archivesButton.click()
    assert window.ui.viewerStack.currentWidget() is window.ui.rawPage
    restored = main_window.MainWindow(
        MockArchiveService([]), settings=window.settings
    )
    try:
        assert restored.theme == "dark"
        restored.ui.lightModeButton.click()
        assert restored.theme == "light"
        assert window.settings.value("appearance/theme") == "light"
    finally:
        restored.close()


def test_all_ui_demo_snapshots_have_local_html_and_assets():
    from html.parser import HTMLParser
    from urllib.parse import urlsplit, unquote
    from frontend.src.archive_service import UI_DEMO_SNAPSHOTS

    class LocalAssets(HTMLParser):
        def handle_starttag(self, tag, attrs):
            for name, value in attrs:
                if name in ("src", "href") and value:
                    url = urlsplit(value)
                    if not url.scheme and url.path:
                        assert (self.base / unquote(url.path)).is_file(), value

    assert len(UI_DEMO_SNAPSHOTS) == 10
    for snapshot in UI_DEMO_SNAPSHOTS:
        assert snapshot.local_path.is_file()
        parser = LocalAssets()
        parser.base = snapshot.local_path.parent
        parser.feed(snapshot.local_path.read_text())


def test_viewing_settings_reach_current_and_new_windows_and_restore(window, app):
    select(window, "valid")
    original = window.ui.rawHtml.toPlainText()
    window.ui.pageZoomInput.setValue(125)
    window.ui.textSizeInput.setValue(18)
    window.ui.fontCombo.setCurrentText("Serif")
    window.open_in_window(window._snapshot)
    popup = window._windows["valid"]
    assert (
        popup.centralWidget().viewing_preferences == window.viewing_preferences
    )
    window.ui.lineSpacingCombo.setCurrentText("Comfortable")
    assert (
        popup.centralWidget().viewing_preferences["spacing"] == "Comfortable"
    )
    assert window.viewer.viewing_preferences["text_size"] == "18 pt"
    assert window.ui.rawHtml.toPlainText() == original
    assert window._snapshot.local_path.read_text() == original
    restored = main_window.MainWindow(
        MockArchiveService([]), settings=window.settings
    )
    try:
        until(app, lambda: restored._search_request is None)
        assert restored.ui.pageZoomInput.value() == 125
        assert restored.ui.fontCombo.currentText() == "Serif"
        restored.ui.resetSettingsButton.click()
        from frontend.src.viewing import DEFAULTS

        assert restored.viewer.viewing_preferences == DEFAULTS
    finally:
        restored.close()


def test_corrupt_viewing_settings_fall_back_to_defaults():
    from frontend.src.viewing import normalize_preferences, DEFAULTS

    assert (
        normalize_preferences(
            {"zoom": "bad", "font": "unknown", "text_size": -1}
        )
        == DEFAULTS
    )


def test_numeric_point_size_is_saved_and_reset(window):
    spin = window.ui.textSizeInput
    assert spin.value() == 12
    assert spin.suffix() == " pt"
    spin.setValue(13)
    assert window.settings.value("viewing/text_size") == "13 pt"
    assert window.viewer.viewing_preferences["text_size"] == "13 pt"
    window.ui.resetSettingsButton.click()
    assert spin.value() == 12


def test_reset_all_settings_restores_theme_and_viewing_in_existing_windows(
    window,
):
    select(window, "valid")
    window.open_in_window(window._snapshot)
    window.ui.darkModeButton.click()
    window.ui.textSizeInput.setValue(24)
    window.ui.fontCombo.setCurrentText("Monospace")
    window.ui.pageZoomInput.setValue(175)
    window.ui.lineSpacingCombo.setCurrentText("Comfortable")
    window.ui.resetSettingsButton.click()
    from frontend.src.viewing import DEFAULTS

    assert window.theme == "light"
    assert window.settings.value("appearance/theme") == "light"
    assert window.viewing_preferences == DEFAULTS
    assert (
        window._windows["valid"].centralWidget().viewing_preferences
        == DEFAULTS
    )
    assert window._snapshot.id == "valid"
    for combo in (window.ui.fontCombo, window.ui.lineSpacingCombo):
        assert "Original" not in [
            combo.itemText(i) for i in range(combo.count())
        ]


def test_numeric_steppers_and_limits(window):
    window.show()
    window.ui.settingsButton.click()
    QApplication.instance().processEvents()
    assert window.ui.pageZoomInput.lineEdit().width() > 30
    assert window.ui.textSizeInput.lineEdit().width() > 30
    window.set_theme("dark")
    QApplication.instance().processEvents()
    assert window.ui.pageZoomInput.lineEdit().width() > 30
    window.set_theme("light")
    QApplication.instance().processEvents()
    assert window.ui.textSizeInput.lineEdit().width() > 30
    u = window.ui
    u.zoomIncrease.click()
    assert u.pageZoomInput.value() == 105
    u.zoomDecrease.click()
    assert u.pageZoomInput.value() == 100
    u.textSizeIncrease.click()
    assert u.textSizeInput.value() == 13
    u.textSizeDecrease.click()
    assert u.textSizeInput.value() == 12
    u.pageZoomInput.setValue(103)
    assert window.viewing_preferences["zoom"] == "103%"
    u.textSizeInput.setValue(32)
    assert not u.textSizeIncrease.isEnabled()
    u.textSizeInput.setValue(10)
    assert not u.textSizeDecrease.isEnabled()
    u.pageZoomInput.setValue(200)
    assert not u.zoomIncrease.isEnabled()
    u.pageZoomInput.setValue(75)
    assert not u.zoomDecrease.isEnabled()
    u.resetSettingsButton.click()
    assert u.zoomDecrease.isEnabled() and u.zoomIncrease.isEnabled()
    assert u.textSizeDecrease.isEnabled() and u.textSizeIncrease.isEnabled()


def test_sidebar_toggle_preserves_archive_and_restores_width(window):
    window.show()
    QApplication.instance().processEvents()
    select(window, "valid")
    window.ui.workspaceSplitter.setSizes([310, 810])
    before = window.ui.workspaceSplitter.sizes()[0]
    source = window.ui.rawHtml.toPlainText()
    window.ui.sidebarToggle.click()
    QApplication.instance().processEvents()
    assert window.ui.sidebar.isHidden()
    assert window.ui.sidebarToggle.isVisible()
    assert window._snapshot.id == "valid"
    assert window.ui.rawHtml.toPlainText() == source
    assert window.ui.viewerStack.currentWidget() is window.ui.webPage
    window.ui.sidebarToggle.click()
    QApplication.instance().processEvents()
    assert not window.ui.sidebar.isHidden()
    assert abs(window.ui.workspaceSplitter.sizes()[0] - before) < 3
    assert window.ui.snapshotList.currentRow() >= 0


def test_tabs_keep_independent_viewers_and_content_modes(window):
    select(window, "valid")
    first = window.viewer
    window.ui.rawButton.click()
    select(window, "missing")
    assert window.tab_bar.count() == 2
    assert window.viewer is not first
    assert window.ui.viewerStack.currentWidget() is window.ui.emptyPage
    window.tab_bar.setCurrentIndex(0)
    assert window.viewer is first
    assert window._snapshot.id == "valid"
    assert window.ui.viewerStack.currentWidget() is window.ui.rawPage
    assert window.ui.rawHtml.toPlainText() == "<h1>Saved page</h1>"
    window.open_in_tab(window._snapshot)
    assert window.tab_bar.count() == 2
    window.ui.textSizeInput.setValue(18)
    assert all(
        tab["viewer"].viewing_preferences["text_size"] == "18 pt"
        for tab in window._tabs.values()
    )


def test_tab_closing_and_reordering_preserve_identity(window):
    select(window, "valid")
    select(window, "missing")
    window.tab_bar.moveTab(0, 1)
    window.tab_bar.setCurrentIndex(1)
    assert window._snapshot.id == "valid"
    window.close_tab(1)
    assert window.tab_bar.count() == 1
    assert window._snapshot.id == "missing"
    window.close_tab(0)
    assert window.tab_bar.count() == 0
    assert window._snapshot is None
    assert not window.ui.openWindowButton.isEnabled()
    assert window.ui.viewerStack.currentWidget() is window.ui.emptyPage
    select(window, "valid")
    assert window.tab_bar.count() == 1
    assert window._snapshot.id == "valid"


def test_tab_close_icon_is_centered_and_closes_correct_tab_after_move(window):
    from frontend.src.main_window import _TabCloseButton
    from PySide6.QtWidgets import QTabBar
    from PySide6.QtCore import QEvent

    window.show()
    select(window, "valid")
    select(window, "missing")
    QApplication.instance().processEvents()
    host = window.tab_bar.tabButton(0, QTabBar.ButtonPosition.LeftSide)
    button = host.findChild(_TabCloseButton)
    assert abs(button.geometry().center().x() - host.rect().center().x()) <= 1
    assert abs(button.geometry().center().y() - host.rect().center().y()) <= 1
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtCore import QPointF

    button.enterEvent(QEnterEvent(QPointF(), QPointF(), QPointF()))
    assert button.graphicsEffect().isEnabled()
    button.leaveEvent(QEvent(QEvent.Type.Leave))
    assert not button.graphicsEffect().isEnabled()
    window.tab_bar.moveTab(0, 1)
    button.click()
    assert window.tab_bar.count() == 1
    assert window._snapshot.id == "missing"


# =============================================================================
# _find_and_create_file_bookmark tests
# =============================================================================


class FileInfo:
    """Simple data class representing file info for testing."""

    def __init__(self, id, url, snapshot_id=None, filename=None):
        self.id = id
        self.url = url
        self.snapshot_id = snapshot_id
        self.filename = filename


class FileBookmarkService:
    """Mock service supporting file bookmark operations."""

    def __init__(self, files=None, base_url="http://localhost:8080"):
        self.files = files or []
        self.base_url = base_url
        self.created_bookmarks = []
        self._bookmark_counter = 0

    async def search_bookmarks(self, query):
        return []

    async def search_snapshots(self, query):
        return []

    async def list_files(self, snapshot_id):
        return self.files

    async def create_bookmark(self, name, *, snapshot_id=None, file_id=None):
        self._bookmark_counter += 1
        bookmark_id = f"bookmark-{self._bookmark_counter:03d}"
        self.created_bookmarks.append(
            {"name": name, "snapshot_id": snapshot_id, "file_id": file_id}
        )
        return bookmark_id


def test_find_and_create_file_bookmark_matches_base_url_prefix(
    app, monkeypatch, tmp_path
):
    """Test matching when URL starts with base_url."""
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    files = [
        FileInfo(id="file-1", url="/data/snap-1/page.html"),
        FileInfo(id="file-2", url="/data/snap-1/assets.css"),
    ]
    service = FileBookmarkService(files, "http://localhost:8080")
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        result = run(
            app,
            win._find_and_create_file_bookmark(
                "Test Bookmark",
                "snap-1",
                "http://localhost:8080/data/snap-1/page.html",
            ),
        )
        assert result == "bookmark-001"
        assert len(service.created_bookmarks) == 1
        assert service.created_bookmarks[0]["file_id"] == "file-1"
    finally:
        win.close()


def test_find_and_create_file_bookmark_matches_relative_path(
    app, monkeypatch, tmp_path
):
    """Test matching when URL is just the relative path."""
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    files = [
        FileInfo(id="file-1", url="/data/snap-1/page.html"),
        FileInfo(id="file-2", url="/data/snap-1/assets.css"),
    ]
    service = FileBookmarkService(files, "http://localhost:8080")
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        result = run(
            app,
            win._find_and_create_file_bookmark(
                "Test Bookmark", "snap-1", "/data/snap-1/page.html"
            ),
        )
        assert result == "bookmark-001"
        assert service.created_bookmarks[0]["file_id"] == "file-1"
    finally:
        win.close()


def test_find_and_create_file_bookmark_matches_exact_url(
    app, monkeypatch, tmp_path
):
    """Test matching when file_url equals the full URL."""
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    files = [
        FileInfo(id="file-1", url="http://example.org/data/page.html"),
    ]
    service = FileBookmarkService(files, "http://localhost:8080")
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        result = run(
            app,
            win._find_and_create_file_bookmark(
                "Test Bookmark", "snap-1", "http://example.org/data/page.html"
            ),
        )
        assert result == "bookmark-001"
        assert service.created_bookmarks[0]["file_id"] == "file-1"
    finally:
        win.close()


def test_find_and_create_file_bookmark_raises_on_no_match(
    app, monkeypatch, tmp_path
):
    """Test that ValueError is raised when no file matches."""
    import pytest

    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    files = [
        FileInfo(id="file-1", url="/data/snap-1/page.html"),
    ]
    service = FileBookmarkService(files, "http://localhost:8080")
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        with pytest.raises(
            ValueError, match="Current page not found in snapshot"
        ):
            run(
                app,
                win._find_and_create_file_bookmark(
                    "Test Bookmark", "snap-1", "/data/snap-1/nonexistent.html"
                ),
            )
        assert len(service.created_bookmarks) == 0
    finally:
        win.close()


def test_find_and_create_file_bookmark_returns_first_match(
    app, monkeypatch, tmp_path
):
    """Test that only the first matching file is used."""
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    files = [
        FileInfo(id="file-2", url="/data/snap-1/page.html"),
        FileInfo(id="file-1", url="/data/snap-1/page.html"),  # Duplicate
    ]
    service = FileBookmarkService(files, "http://localhost:8080")
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        result = run(
            app,
            win._find_and_create_file_bookmark(
                "Test Bookmark", "snap-1", "/data/snap-1/page.html"
            ),
        )
        assert result == "bookmark-001"
        assert (
            service.created_bookmarks[0]["file_id"] == "file-2"
        )  # First in list
    finally:
        win.close()


def test_find_and_create_file_bookmark_matches_with_base_url_concatenation(
    app, monkeypatch, tmp_path
):
    """Test matching when base_url + file_url matches the target URL."""
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    files = [
        FileInfo(id="file-1", url="/page.html"),
    ]
    service = FileBookmarkService(files, "http://example.org/api")
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        # URL is base_url + file_url = "http://example.org/api/page.html"
        result = run(
            app,
            win._find_and_create_file_bookmark(
                "Test Bookmark", "snap-1", "http://example.org/api/page.html"
            ),
        )
        assert result == "bookmark-001"
        assert service.created_bookmarks[0]["file_id"] == "file-1"
    finally:
        win.close()


def test_find_and_create_file_bookmark_strips_fragment(
    app, monkeypatch, tmp_path
):
    """Test that fragments are stripped from URL before matching."""
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    files = [
        FileInfo(id="file-1", url="/data/snap-1/page.html"),
        FileInfo(id="file-2", url="/data/snap-1/assets.css"),
    ]
    service = FileBookmarkService(files, "http://localhost:8080")
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        # URL with fragment should match the file without fragment
        result = run(
            app,
            win._find_and_create_file_bookmark(
                "Test Bookmark",
                "snap-1",
                "http://localhost:8080/data/snap-1/page.html#section",
            ),
        )
        assert result == "bookmark-001"
        assert len(service.created_bookmarks) == 1
        assert service.created_bookmarks[0]["file_id"] == "file-1"
    finally:
        win.close()


def test_find_and_create_file_bookmark_strips_fragment_relative(
    app, monkeypatch, tmp_path
):
    """Test that fragments are stripped for relative paths."""
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    files = [
        FileInfo(id="file-1", url="/data/snap-1/page.html"),
    ]
    service = FileBookmarkService(files, "http://localhost:8080")
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        result = run(
            app,
            win._find_and_create_file_bookmark(
                "Test Bookmark", "snap-1", "/data/snap-1/page.html#anchor"
            ),
        )
        assert result == "bookmark-001"
        assert service.created_bookmarks[0]["file_id"] == "file-1"
    finally:
        win.close()


def test_statistics_wheel_zoom_keeps_scale_after_viewport_resize(window, app):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent

    window.show()
    window.ui.statisticsButton.click()
    panel = window.statistics_widget
    panel.stacked_content.setCurrentWidget(panel.stats_page)
    graph = panel.graph
    graph.add_data("Snapshots", [1, 2], [1, 2], "green")
    graph.update_graph()
    app.processEvents()
    fit_scale = graph.zoom

    viewport = graph.viewport()
    for _ in range(8):
        center = viewport.rect().center()
        event = QWheelEvent(
            QPointF(center),
            QPointF(viewport.mapToGlobal(center)),
            QPoint(),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        app.sendEvent(viewport, event)
        app.processEvents()

    zoomed_scale = graph.zoom
    assert zoomed_scale > fit_scale * 2
    assert max(graph.horizontalScrollBar().maximum(), graph.verticalScrollBar().maximum()) > 0
    window.resize(window.width() + 100, window.height() + 100)
    app.processEvents()
    assert graph.zoom == pytest.approx(zoomed_scale)

    QTest.keyClick(graph, Qt.Key.Key_0)
    app.processEvents()
    assert graph.zoom < zoomed_scale
    assert graph.horizontalScrollBar().maximum() == 0
    assert graph.verticalScrollBar().maximum() == 0


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_statistics_scrolls_at_small_sizes_and_numbers_panel_can_collapse(window, app, theme):
    default_height = window.minimumHeight()
    window.set_theme(theme, persist=False)
    window.show()
    window.ui.statisticsButton.click()
    panel = window.statistics_widget
    panel.custom_radio.click()
    panel.stacked_content.setCurrentWidget(panel.stats_page)
    scroll_area = window.ui.statisticsScrollArea
    vertical_bar = scroll_area.verticalScrollBar()
    horizontal_bar = scroll_area.horizontalScrollBar()
    window.resize(1400, 900)
    app.processEvents()
    assert vertical_bar.maximum() == 0
    assert horizontal_bar.maximum() == 0

    assert window.minimumHeight() < default_height
    window.resize(window.minimumWidth(), window.minimumHeight())
    until(app, lambda: scroll_area.widget().width() == scroll_area.viewport().width())
    assert window.height() == window.minimumHeight()
    assert vertical_bar.maximum() > 0
    assert horizontal_bar.maximum() == 0
    assert scroll_area.widget().width() == scroll_area.viewport().width()
    assert panel.custom_end.y() > panel.custom_start_check.geometry().bottom()
    assert panel.splitter.orientation() == Qt.Orientation.Vertical

    for control in (
        panel.custom_start,
        panel.custom_start_check,
        panel.custom_end,
        panel.custom_end_check,
    ):
        assert control.isVisible()
        assert control.width() >= control.sizeHint().width()
    assert panel.custom_start.geometry().bottom() < panel.custom_start_check.y()
    assert panel.custom_end.geometry().bottom() < panel.custom_end_check.y()

    vertical_bar.setValue(vertical_bar.maximum())
    assert scroll_area.widget().y() < 0

    splitter = panel.splitter
    assert splitter.isVisible()
    assert all(splitter.sizes())
    splitter.moveSplitter(splitter.height(), 1)
    assert splitter.sizes()[1] == 0
    splitter.moveSplitter(splitter.height() // 2, 1)
    assert splitter.sizes()[1] > 0

    window.resize(1400, 900)
    QTest.qWait(20)
    assert panel.splitter.orientation() == Qt.Orientation.Horizontal
    assert panel.custom_end.y() == panel.custom_start.y()
    assert vertical_bar.maximum() == 0

    window.ui.archivesButton.click()
    assert window.minimumHeight() == default_height


def test_US_2_2_T_5_embedded_statistics_generates_table_and_graph(window, app):
    async def generate():
        window.ui.statisticsButton.click()
        panel = window.statistics_widget
        panel.week_radio.click()
        panel.generate_button.click()
        assert panel.task is not None
        await panel.task
        assert panel.stats is not None
        assert panel.stacked_content.currentWidget() is panel.stats_page
        assert panel.generate_button.isEnabled()
        assert panel.graph._plot_data
        assert panel.stats_table.item(0, 0).text()
        for row, field in enumerate(
            ("snapshots", "files", "size", "urls", "hosts"), start=1
        ):
            value = getattr(panel.stats.overall, field)
            expected = panel._pprint_bytes(value) if field == "size" else str(value)
            assert panel.stats_table.item(row, 0).text() == expected
        window.ui.archivesButton.click()
        window.ui.statisticsButton.click()
        assert panel.stacked_content.currentWidget() is panel.stats_page

    run(app, generate())


def test_US_2_2_T_5_sample_label_and_injected_api(window, app, monkeypatch, tmp_path):
    assert window.statistics_sample_label.text() == "Statistics: sample data"
    assert window.statusBar().isAncestorOf(window.statistics_sample_label)
    api = object()
    settings = QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat)
    other = main_window.MainWindow(MockArchiveService([]), demo=True, settings=settings, statistics_api=api)
    assert other.statistics_widget.api is api
    assert other.statistics_sample_label is None
    until(app, lambda: other._search_request is None)
    other.close()


@pytest.mark.parametrize("action", ["cancel", "close"])
def test_US_2_2_T_5_cancel_generation(window, app, action):
    import asyncio

    async def cancel_generation():
        panel = window.statistics_widget
        started = asyncio.Event()

        async def wait_for_statistics():
            started.set()
            await asyncio.Event().wait()

        panel._get_staistics = wait_for_statistics
        panel.generate_button.click()
        task = panel.task
        await started.wait()
        if action == "cancel":
            panel.cancel_button.click()
        else:
            window.close()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert panel.task is None

    run(app, cancel_generation())


def test_qt_font_chooser_persists_family_style_and_effects(window, app):
    from PySide6.QtGui import QFont, QFontDatabase
    from frontend.src.viewing import DEFAULTS, reading_script

    select(window, "valid")
    window.open_in_window(window._snapshot)
    family = next(
        name
        for name in ("Arial", "DejaVu Sans", "Liberation Sans", "Helvetica")
        if name in QFontDatabase.families()
    )
    font = QFont(family, 18)
    font.setWeight(QFont.Weight.Bold)
    font.setItalic(True)
    font.setUnderline(True)
    from PySide6.QtCore import QTimer

    def accept_dialog():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, main_window.QFontDialog)
        dialog.setCurrentFont(font)
        dialog.accept()

    QTimer.singleShot(0, accept_dialog)
    window.ui.addFontButton.click()
    assert window.viewing_preferences["font"] == font.family()
    assert window.viewing_preferences["text_size"] == "18 pt"
    saved_font = QFont()
    assert saved_font.fromString(window.viewing_preferences["font_details"])
    assert saved_font.family() == font.family()
    assert saved_font.bold() and saved_font.italic() and saved_font.underline()
    assert window.viewer.viewing_preferences == window.viewing_preferences
    assert (
        window._windows["valid"].centralWidget().viewing_preferences
        == window.viewing_preferences
    )
    script = reading_script(window.viewing_preferences)
    assert '"weight": 700' in script and '"italic": true' in script
    assert '"decoration": "underline"' in script
    restored = main_window.MainWindow(MockArchiveService([]), settings=window.settings)
    try:
        until(app, lambda: restored._search_request is None)
        assert restored.viewing_preferences == window.viewing_preferences
    finally:
        restored.close()
    before = dict(window.viewing_preferences)
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
    window.ui.addFontButton.click()
    assert window.viewing_preferences == before
    window.reset_viewing_preferences()
    assert window.viewing_preferences == DEFAULTS
    assert not window.settings.contains("viewing/font_details")


def test_japanese_preedit_keeps_results_until_commit_and_preserves_url(window, app):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QInputMethodEvent
    from PySide6.QtWidgets import QApplication

    search = window.ui.searchInput
    assert search.testAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled)
    original_count = window.ui.snapshotList.count()
    QApplication.sendEvent(search, QInputMethodEvent("にほん", []))
    assert search.is_composing and search.text() == ""
    assert window.ui.snapshotList.count() == original_count
    committed = QInputMethodEvent()
    committed.setCommitString("日本")
    QApplication.sendEvent(search, committed)
    assert not search.is_composing
    assert search.text() == "日本"
    until(app, lambda: window.ui.snapshotList.count() == 0)
    url = window.ui.urlInput
    url.setText("https://")
    QApplication.sendEvent(url, QInputMethodEvent("にほん", []))
    requests = []
    window.capture_requested.connect(requests.append)
    window.request_capture()
    assert requests == []
    committed = QInputMethodEvent()
    committed.setCommitString("日本.example/")
    QApplication.sendEvent(url, committed)
    window.request_capture()
    assert requests == ["https://日本.example/"]


def test_tab_drag_outside_strip_preserves_tabs_and_close_identity(window):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    window.show()
    select(window, "valid")
    select(window, "missing")
    bar = window.tab_bar
    QApplication.instance().processEvents()
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
    QTest.mouseMove(bar, QPoint(bar.width() + 300, -100))
    QTest.mouseRelease(
        bar, Qt.MouseButton.LeftButton, pos=QPoint(bar.width() + 300, -100)
    )
    assert {bar.tabData(i) for i in range(bar.count())} == {"valid", "missing"}
    assert bar._drag_offset is None
    window._close_tab_id("valid")
    assert bar.count() == 1 and bar.tabData(0) == "missing"


def test_statistics_focus_outline_tracks_keyboard_and_mouse(window):
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt

    window.show()
    window.ui.statisticsButton.click()
    panel = window.statistics_widget
    QTest.mouseClick(panel.month_radio, Qt.MouseButton.LeftButton)
    assert panel.month_radio.isChecked()
    assert panel.property("keyboardNavigation") is False
    QTest.keyClick(panel.month_radio, Qt.Key.Key_Tab)
    assert panel.property("keyboardNavigation") is True
    QTest.mouseClick(panel.month_radio, Qt.MouseButton.LeftButton)
    assert panel.property("keyboardNavigation") is False
    assert panel.month_radio.isChecked()


def test_drag_reorders_complete_tabs_immediately(window):
    from PySide6.QtCore import Qt, QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    window.show()
    select(window, "valid")
    select(window, "missing")
    bar = window.tab_bar
    QApplication.instance().processEvents()
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
    position = QPointF(bar.tabRect(1).center())
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        position,
        position,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(bar, event)
    assert [bar.tabData(i) for i in range(2)] == ["missing", "valid"]
    assert window._snapshot.id == "valid"
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=position.toPoint())
    QApplication.instance().processEvents()
    assert [bar.tabData(i) for i in range(2)] == ["missing", "valid"]
    close_host = bar.tabButton(1, bar.ButtonPosition.LeftSide)
    close_host.findChild(main_window._TabCloseButton).click()
    assert bar.count() == 1 and bar.tabData(0) == "missing"


def test_export_button_open_file_explorer(window, monkeypatch):
    window._perform_export_task = Mock()

    monkeypatch.setattr(
        main_window.QFileDialog,
        "getExistingDirectory",
        lambda *args: "/tmp/exports",
    )

    window.ui.exportButton.click()
    window._perform_export_task.assert_called_once_with("/tmp/exports", "ALL")


def test_export_button_clicked(window, monkeypatch):
    window._perform_export_task = Mock()
    window.current_snapshot = Mock(return_value="snap-1")
    monkeypatch.setattr(
        main_window.QFileDialog,
        "getExistingDirectory",
        lambda *args: "/tmp/exports",
    )
    window.export_button_control = Mock()

    window.ui.exportSnapButton.click()

    window.current_snapshot.assert_called_once()
    window._perform_export_task.assert_called_once_with(
        "/tmp/exports", "snap-1"
    )


def test_open_file_browser_dialog_disable_button(window, monkeypatch):
    window._perform_export_task = Mock()
    monkeypatch.setattr(
        main_window.QFileDialog,
        "getExistingDirectory",
        lambda *args: "/tmp/exports",
    )
    window.ui.exportButton.click()
    assert not window.ui.exportButton.isEnabled()


def test_open_file_browser_no_options(window, monkeypatch):
    critical = Mock()
    get_directory = Mock()
    perform_export = Mock()

    monkeypatch.setattr(main_window.QMessageBox, "critical", critical)
    monkeypatch.setattr(
        main_window.QFileDialog, "getExistingDirectory", get_directory
    )

    window._perform_export_task = perform_export
    window.open_file_browser_dialog(None)

    critical.assert_called_once()
    get_directory.assert_not_called()
    perform_export.assert_not_called()


def test_perform_export_task(window, monkeypatch):
    task = Mock()

    window._service.export_archive = Mock(return_value=Mock())

    monkeypatch.setattr(
        main_window.asyncio, "create_task", Mock(return_value=task)
    )

    window._perform_export_task("/tmp/exports", "ALL")

    window._service.export_archive.assert_called_once_with(
        "ALL", "/tmp/exports"
    )

    task.add_done_callback.assert_called_once_with(window._on_export_finish)


def test_export_fin_success(window, monkeypatch):
    task = Mock()
    task.cancelled.return_value = False
    task.exception.return_value = None
    task.result.return_value = "/tmp/exports/archive.zip"

    window.ui.exportButton.setEnabled(False)

    messages = []
    monkeypatch.setattr(
        main_window.QMessageBox,
        "information",
        lambda *args: messages.append(args),
    )
    window.ui.exportButton.setEnabled(False)
    window._on_export_finish(task)

    assert len(messages) == 1
    assert window.ui.exportButton.isEnabled()


def test_export_fin_fail(window, monkeypatch):
    task = Mock()
    task.cancelled.return_value = False
    task.exception.return_value = Exception("Export failed")

    messages = []
    monkeypatch.setattr(
        main_window.QMessageBox,
        "critical",
        lambda *args: messages.append(args),
    )
    window.ui.exportButton.setEnabled(False)
    window._on_export_finish(task)

    assert len(messages) == 1
    assert window.ui.exportButton.isEnabled()


# =============================================================================
# File bookmark race condition tests
# =============================================================================

class DelayedFileService(MockArchiveService):
    """Mock service that delays file loading to simulate network latency."""

    def __init__(self, snapshots=None, base_url="http://localhost:8080"):
        super().__init__(snapshots, base_url=base_url)
        self._file_load_event = asyncio.Event()
        self._file_load_result = None

    async def load_file(self, file_id: str) -> ArchiveDocument:
        """Delay file loading until manually released."""
        await self._file_load_event.wait()
        if self._file_load_result is None:
            raise FileNotFoundError(f"File not found: {file_id}")
        return self._file_load_result

    def release_file_load(self, document: ArchiveDocument):
        """Release the delayed file load with the given document."""
        self._file_load_result = document
        self._file_load_event.set()


def test_file_bookmark_tab_close_during_load(app, monkeypatch, tmp_path):
    """Test that closing a tab during file bookmark load doesn't crash.

    This tests the race condition where:
    1. A file bookmark navigation is initiated
    2. The tab is closed while the async load is pending
    3. The async callback fires after tab closure
    
    Without the fix, this would raise a KeyError when accessing self._tabs.
    """
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    
    # Setup: Create a snapshot and service with delayed file loading
    html = tmp_path / "page.html"
    html.write_text("<h1>Original page</h1>")
    
    snapshots = [
        Snapshot(
            "snap-1", 
            "https://example.org/page.html", 
            datetime.now(timezone.utc), 
            html
        )
    ]
    
    service = DelayedFileService(snapshots)
    
    # Add a file to the snapshot
    file_id = service.add_file(
        "snap-1", 
        "/page.html", 
        "<h1>Bookmarked file content</h1>"
    )
    
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        # Wait for initial search to complete
        until(app, lambda: win._search_request is None)
        
        # Open a snapshot in a tab
        select(win, "snap-1")
        
        # Verify tab is open
        assert "snap-1" in win._tabs
        assert win.tab_bar.count() == 1
        
        # Create a bookmark for the file
        bookmark_id = run(
            app,
            service.create_bookmark("Test", file_id=file_id)
        )
        
        # Manually trigger file navigation (simulates clicking the bookmark)
        file_info = run(
            app,
            service.get_file_info(file_id)
        )
        
        # Call _navigate_viewer_to_file which starts the async task
        win._navigate_viewer_to_file("snap-1", file_info)
        
        # Verify the async task is pending (_bookmark_nav_request is set)
        assert win._bookmark_nav_request is not None
        
        # Close the tab while file loading is in progress
        win.close_tab(0)
        
        # Verify tab is closed
        assert "snap-1" not in win._tabs
        assert win.tab_bar.count() == 0
        
        # Now simulate the async load completing (this would have crashed
        # with KeyError before the fix)
        document = ArchiveDocument(
            "<h1>Bookmarked file content</h1>",
            url="/page.html"
        )
        
        # Get the request_id from the pending task
        request_id = win._bookmark_nav_request
        
        # Release the delayed file load
        service.release_file_load(document)
        
        # Process the event loop to let the callback fire
        until(app, lambda: win._bookmark_nav_request is None)
        
        # If we get here without an exception, the test passes
        # The fix prevents KeyError by checking if snapshot_id in self._tabs
        assert win._tabs == {}  # Window is still in a clean state
    finally:
        win.close()


def test_file_bookmark_tab_close_preserves_other_tabs(app, monkeypatch, tmp_path):
    """Test that closing one tab during file load doesn't affect other tabs.

    Verifies that the defensive check in _show_file properly handles
    the case where the specific tab is closed but others remain open.
    """
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)
    
    # Setup with two snapshots
    html1 = tmp_path / "page1.html"
    html1.write_text("<h1>Page 1</h1>")
    html2 = tmp_path / "page2.html"
    html2.write_text("<h1>Page 2</h1>")
    
    snapshots = [
        Snapshot("snap-1", "https://example.org/1", datetime.now(timezone.utc), html1),
        Snapshot("snap-2", "https://example.org/2", datetime.now(timezone.utc), html2),
    ]
    
    service = DelayedFileService(snapshots)
    
    # Add file to snap-1 (the one we'll close)
    file_id = service.add_file("snap-1", "/page.html", "<h1>File content</h1>")
    
    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    
    win = main_window.MainWindow(service, demo=True, settings=settings)
    try:
        until(app, lambda: win._search_request is None)
        
        # Open both snapshots
        select(win, "snap-1")
        select(win, "snap-2")
        
        assert win.tab_bar.count() == 2
        
        # Start file navigation in snap-1
        file_info = run(app, service.get_file_info(file_id))
        win._navigate_viewer_to_file("snap-1", file_info)
        
        # Close snap-1 (but keep snap-2 open)
        win.close_tab(0)
        
        # Verify snap-1 is closed but snap-2 remains
        assert "snap-1" not in win._tabs
        assert "snap-2" in win._tabs
        assert win.tab_bar.count() == 1
        
        # Complete the file load (would crash with KeyError before fix)
        document = ArchiveDocument("<h1>File content</h1>")
        service.release_file_load(document)
        
        until(app, lambda: win._bookmark_nav_request is None)
        
        # Verify snap-2 is still intact
        assert "snap-2" in win._tabs
        assert win._snapshot.id == "snap-2"
    finally:
        win.close()
