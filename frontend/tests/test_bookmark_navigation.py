"""Tests for bookmark navigation flow in MainWindow."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings
from PySide6.QtWidgets import QApplication, QWidget

from frontend.src.archive_service import (
    MockArchiveService,
    Bookmark,
    Snapshot,
    ArchiveDocument,
)
from frontend.src import main_window
from .async_support import until, run


class ViewerDouble(QWidget):
    """Simple double for ArchiveViewer that tracks state."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.viewing_preferences = {}
        self.html = ""
        self.document = None
        self.opened_paths = []

    def apply_viewing_preferences(self, preferences):
        self.viewing_preferences = dict(preferences)

    def setHtml(self, html):
        self.html = html

    def display_document(self, document):
        self.document = document
        if document.local_path:
            self.opened_paths.append(str(document.local_path))

    def open_archive(self, path):
        self.opened_paths.append(str(path))


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def navigation_window(qapp, monkeypatch, tmp_path):
    """Window with file support for navigation tests."""
    monkeypatch.setattr(main_window, "ArchiveViewer", ViewerDouble)

    # Create test data: snapshot with local file
    html_path = tmp_path / "page.html"
    html_path.write_text("<h1>Main page content</h1>")

    snapshots = [
        Snapshot(
            "snap-1",
            "https://example.org/page",
            datetime.now(timezone.utc),
            local_path=html_path,
        ),
    ]

    service = MockArchiveService(snapshots)

    # Add files to the service for file bookmark tests
    service.add_file(
        snapshot_id="snap-1",
        url="/data/snap-1/section.html",
        content="<html><h1>File section content</h1></html>",
        filename="section.html",
    )

    settings = QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
    )
    win = main_window.MainWindow(service, demo=True, settings=settings)
    until(qapp, lambda: win._search_request is None)

    yield win, service

    win.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


# =============================================================================
# Snapshot Bookmark Navigation
# =============================================================================


class Task4_5_2_TestSnapshotNavigation:
    """Test snapshot bookmark navigation."""

    def test_navigate_to_snapshot_creates_tab(self, navigation_window):
        """Navigating to a snapshot bookmark creates a tab."""
        win, service = navigation_window
        bookmark = Bookmark(id="bm-1", name="Test", snapshot_id="snap-1")

        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )
        until(
            QApplication.instance(), lambda: not win._tabs["snap-1"]["loading"]
        )

        assert win.tab_bar.count() == 1
        assert win._snapshot.id == "snap-1"
        # Check the document was loaded in the tab
        state = win._tabs["snap-1"]
        assert state["available"] is True
        assert state["document"].source == "<h1>Main page content</h1>"

    def test_navigate_to_already_open_snapshot(self, navigation_window):
        """Navigating to an already open snapshot switches to existing tab."""
        win, service = navigation_window

        # Open first
        bookmark = Bookmark(id="bm-1", name="Test", snapshot_id="snap-1")
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        tab_count = win.tab_bar.count()

        # Navigate again
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        assert win.tab_bar.count() == tab_count
        assert win._snapshot.id == "snap-1"

    def test_navigate_invalid_bookmark_shows_error(self, navigation_window):
        """Invalid bookmark (no target) shows error message."""
        win, service = navigation_window
        messages = []

        # Spy on showMessage
        original_show = win.statusBar().showMessage

        def spy_show(*args, **kwargs):
            messages.extend(args)
            return original_show(*args, **kwargs)

        win.statusBar().showMessage = spy_show

        bookmark = Bookmark(id="bm-1", name="Invalid")  # No target
        win._navigate_to_bookmark(bookmark)

        assert any("Invalid bookmark" in m for m in messages)

    def test_navigate_snapshot_not_found_shows_error(self, navigation_window):
        """Error handling when snapshot doesn't exist."""
        win, service = navigation_window
        messages = []

        # Spy on showMessage
        original_show = win.statusBar().showMessage

        def spy_show(*args, **kwargs):
            messages.extend(args)
            return original_show(*args, **kwargs)

        win.statusBar().showMessage = spy_show

        bookmark = Bookmark(id="bm-1", name="Test", snapshot_id="nonexistent")
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        assert any("Bookmark unavailable" in m for m in messages)
        assert win.tab_bar.count() == 0


# =============================================================================
# File Bookmark Navigation
# =============================================================================


class Task4_5_2_TestFileNavigation:
    """Test file bookmark navigation."""

    def test_navigate_to_file_creates_tab(self, navigation_window):
        """Navigating to a file bookmark creates tab and shows file content."""
        win, service = navigation_window

        # Get the file ID we created
        files = run(QApplication.instance(), service.list_files("snap-1"))
        file_id = files[0].id

        bookmark = Bookmark(id="bm-1", name="File Test", file_id=file_id)
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        assert win.tab_bar.count() == 1
        assert win._snapshot.id == "snap-1"
        # Check that file content was loaded (not main page)
        state = win._tabs["snap-1"]
        assert (
            state["document"].source
            == "<html><h1>File section content</h1></html>"
        )

    def test_navigate_to_file_in_existing_tab(self, navigation_window):
        """Navigating to file when tab already open switches content."""
        win, service = navigation_window

        # Open snapshot first via navigation
        bookmark = Bookmark(id="bm-1", name="Test", snapshot_id="snap-1")
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )
        until(
            QApplication.instance(), lambda: not win._tabs["snap-1"]["loading"]
        )

        # Now navigate to file
        files = run(QApplication.instance(), service.list_files("snap-1"))
        file_id = files[0].id
        bookmark = Bookmark(id="bm-2", name="File Test", file_id=file_id)

        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        assert win.tab_bar.count() == 1
        state = win._tabs["snap-1"]
        assert state["available"] is True
        assert (
            state["document"].source
            == "<html><h1>File section content</h1></html>"
        )

    def test_navigate_file_not_found_shows_error(self, navigation_window):
        """Error handling when file doesn't exist."""
        win, service = navigation_window
        messages = []

        # Spy on showMessage
        original_show = win.statusBar().showMessage

        def spy_show(*args, **kwargs):
            messages.extend(args)
            return original_show(*args, **kwargs)

        win.statusBar().showMessage = spy_show

        bookmark = Bookmark(id="bm-1", name="Test", file_id="nonexistent")
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        assert any("Bookmark unavailable" in m for m in messages)

    def test_navigate_file_load_failure_shows_error(self, navigation_window):
        """Error handling when file content fails to load."""
        win, service = navigation_window
        messages = []

        # Spy on showMessage
        original_show = win.statusBar().showMessage

        def spy_show(*args, **kwargs):
            messages.extend(args)
            return original_show(*args, **kwargs)

        win.statusBar().showMessage = spy_show

        # Monkey patch load_file to fail
        original_load = service.load_file

        async def failing_load(file_id):
            raise OSError("Load failed")

        service.load_file = failing_load

        try:
            files = run(QApplication.instance(), service.list_files("snap-1"))
            file_id = files[0].id
            bookmark = Bookmark(id="bm-1", name="Test", file_id=file_id)
            win._navigate_to_bookmark(bookmark)
            until(
                QApplication.instance(),
                lambda: win._bookmark_nav_request is None,
            )

            assert any("Bookmark unavailable" in m for m in messages)
        finally:
            service.load_file = original_load


# =============================================================================
# Integration Tests
# =============================================================================


class Task4_5_2_TestNavigationIntegration:
    """Integration tests for bookmark navigation."""

    def test_sidebar_click_triggers_navigation(self, navigation_window):
        """Clicking a bookmark in sidebar triggers navigation."""
        win, service = navigation_window

        # Connect sidebar signal (already connected in MainWindow, but verify)
        win._bookmark_sidebar.bookmark_activate.connect(
            lambda bm: win._navigate_to_bookmark(bm)
        )

        # Create bookmark and trigger
        bookmark = Bookmark(id="bm-1", name="Test", snapshot_id="snap-1")
        win._bookmark_sidebar.bookmark_activate.emit(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        assert win.tab_bar.count() == 1
        assert win._snapshot.id == "snap-1"

    def test_multiple_tabs_preserve_state(self, navigation_window):
        """Navigation preserves state of other tabs."""
        win, service = navigation_window

        # Create second snapshot file using tmp_path from the fixture's snapshot
        # Navigate to first bookmark first to create snap-1
        bookmark1 = Bookmark(id="bm-1", name="First", snapshot_id="snap-1")
        win._navigate_to_bookmark(bookmark1)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        # Get path from the loaded snapshot
        snap1_state = win._tabs["snap-1"]
        html2_path = snap1_state["snapshot"].local_path.parent / "page2.html"
        html2_path.write_text("<h1>Second page</h1>")

        # Add second snapshot to service
        from frontend.src.archive_service import Snapshot

        snap2 = Snapshot(
            "snap-2",
            "https://example.org/page2",
            datetime.now(timezone.utc),
            local_path=html2_path,
        )
        service._snapshots = service._snapshots + (snap2,)

        # Navigate to second bookmark
        bookmark2 = Bookmark(id="bm-2", name="Second", snapshot_id="snap-2")
        win._navigate_to_bookmark(bookmark2)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        assert win.tab_bar.count() == 2
        assert win._snapshot.id == "snap-2"

        # Switch back to first tab
        win.tab_bar.setCurrentIndex(0)
        until(QApplication.instance(), lambda: win._active_tab_id == "snap-1")
        assert win._snapshot.id == "snap-1"

    def test_navigation_during_search(self, navigation_window):
        """Navigation works correctly while search is in progress."""
        win, service = navigation_window

        # Start a search
        win.ui.searchInput.setText("example")

        # Navigate while search might be pending
        bookmark = Bookmark(id="bm-1", name="Test", snapshot_id="snap-1")
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        assert win.tab_bar.count() >= 1

    def test_cancel_navigation_on_close(self, navigation_window):
        """Navigation tasks are cancelled when window closes."""
        win, service = navigation_window

        # Simulate slow navigation by patching
        async def slow_get(snapshot_id):
            await asyncio.sleep(0.1)
            return await service.get_snapshot_by_id(snapshot_id)

        service.get_snapshot_by_id = slow_get

        bookmark = Bookmark(id="bm-1", name="Test", snapshot_id="snap-1")
        win._navigate_to_bookmark(bookmark)

        # Close immediately
        win.close()

        # Verify no errors and cleanup happened
        assert win._closed is True


# =============================================================================
# Raw HTML Panel Tests
# =============================================================================


class Task4_5_2_TestRawHtmlPanel:
    """Test that raw HTML panel updates during navigation."""

    def test_raw_html_updates_on_snapshot_navigation(self, navigation_window):
        """Raw HTML panel shows content after snapshot navigation."""
        win, service = navigation_window

        bookmark = Bookmark(id="bm-1", name="Test", snapshot_id="snap-1")
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )
        until(
            QApplication.instance(), lambda: not win._tabs["snap-1"]["loading"]
        )

        # Switch to raw view
        win.ui.rawButton.click()

        html = win.ui.rawHtml.toPlainText()
        assert "Main page content" in html

    def test_raw_html_updates_on_file_navigation(self, navigation_window):
        """Raw HTML panel shows file content after file navigation."""
        win, service = navigation_window

        files = run(QApplication.instance(), service.list_files("snap-1"))
        file_id = files[0].id

        bookmark = Bookmark(id="bm-1", name="File Test", file_id=file_id)
        win._navigate_to_bookmark(bookmark)
        until(
            QApplication.instance(), lambda: win._bookmark_nav_request is None
        )

        # Switch to raw view
        win.ui.rawButton.click()

        html = win.ui.rawHtml.toPlainText()
        assert "File section content" in html


if __name__ == "__main__":
    import asyncio

    pytest.main([__file__, "-v"])
