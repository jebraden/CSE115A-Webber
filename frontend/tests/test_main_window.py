"""Central-shell interaction tests; Chromium itself is tested by a GUI smoke run."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings
from PySide6.QtWidgets import QApplication, QWidget
from frontend.src.archive_service import MockArchiveService, Snapshot, ArchiveDocument
from frontend.src import main_window
from .async_support import until, run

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


def test_navigation_keeps_statistics_empty(window):
    window.ui.statisticsButton.click()
    assert window.ui.mainStack.currentWidget() is window.ui.statisticsPage
    assert window.ui.statisticsPage.findChildren(QWidget) == []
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

    assert len(UI_DEMO_SNAPSHOTS) == 9
    for snapshot in UI_DEMO_SNAPSHOTS:
        assert snapshot.local_path.is_file()
        parser = LocalAssets()
        parser.base = snapshot.local_path.parent
        parser.feed(snapshot.local_path.read_text())


def test_viewing_settings_reach_current_and_new_windows_and_restore(window):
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
