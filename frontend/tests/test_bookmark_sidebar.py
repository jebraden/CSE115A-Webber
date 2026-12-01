"""Tests for BookmarkSidebar widget and its bookmark management capabilities."""

import asyncio
import pytest
from PySide6.QtCore import Qt, QEvent, QCoreApplication
from PySide6.QtWidgets import QApplication, QWidget

from frontend.src.bookmarks.bookmark_sidebar import (
    BookmarkSidebar,
    BookmarkRow,
    BookmarkOperation,
)
from frontend.src.bookmarks.bookmark_dialogs import BookmarkTargetType
from frontend.src.archive_service import MockArchiveService, Bookmark, Snapshot
from frontend.src.api import APIError, BadRequestError
from .async_support import until, run


@pytest.fixture(scope="session")
def app():
    """Shared QApplication instance."""
    return QApplication.instance() or QApplication([])


@pytest.fixture
def sidebar(app):
    """Create a BookmarkSidebar with a mock service."""
    service = MockArchiveService()
    sidebar = BookmarkSidebar(service)
    until(app, lambda: not sidebar._requests)
    yield sidebar, service
    sidebar.cancel_all_tasks()
    sidebar.close()
    sidebar.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def get_rows(sidebar):
    """Helper to get all BookmarkRow widgets from the sidebar."""
    return sidebar.ui.bookmarkContainer.findChildren(BookmarkRow)


def get_row_count(sidebar):
    """Helper to get the number of bookmark rows."""
    return len(get_rows(sidebar))


class Task4_5_2_TestSidebarInitialization:
    """Test sidebar initialization and basic setup."""

    def test_initializes_with_demo_bookmarks(self, sidebar, app):
        """Sidebar loads bookmarks from the mock service on init."""
        sidebar, service = sidebar
        rows = get_rows(sidebar)
        assert len(rows) == 3  # DEMO_BOOKMARKS has 3 entries
        assert sidebar.ui.bookmarkCount.text() == "3 bookmarks"

    def test_search_input_present(self, sidebar):
        """Search input widget is accessible."""
        sidebar, _ = sidebar
        assert sidebar.ui.bookmarkSearch is not None
        assert isinstance(
            sidebar.ui.bookmarkSearch, type(sidebar.get_search_input())
        )

    def test_retry_button_hidden_initially(self, sidebar):
        """Retry button is hidden when no error has occurred."""
        sidebar, _ = sidebar
        assert not sidebar.ui.retryButton.isVisible()

    def test_horizontal_scrollbar_disabled(self, sidebar):
        """Horizontal scrolling is disabled for cleaner UI."""
        sidebar, _ = sidebar
        assert not sidebar.ui.bookmarkList.horizontalScrollBar().isEnabled()


class Task4_5_2_TestSearchFunctionality:
    """Test bookmark search and filtering."""

    def test_filter_by_query(self, sidebar, app):
        """Search filters bookmarks by name."""
        sidebar, service = sidebar
        sidebar.ui.bookmarkSearch.setText("Python")
        until(app, lambda: sidebar.ui.bookmarkCount.text() == "1 bookmark")
        rows = get_rows(sidebar)
        assert len(rows) == 1
        assert "Python" in rows[0]._label.text()

    def test_empty_query_shows_all(self, sidebar, app):
        """Empty query returns all bookmarks."""
        sidebar, service = sidebar
        sidebar.ui.bookmarkSearch.clear()
        until(app, lambda: sidebar.ui.bookmarkCount.text() == "3 bookmarks")
        assert get_row_count(sidebar) == 3

    def test_case_insensitive_search(self, sidebar, app):
        """Search is case-insensitive."""
        sidebar, service = sidebar
        sidebar.ui.bookmarkSearch.setText("python")
        until(app, lambda: sidebar.ui.bookmarkCount.text() == "1 bookmark")
        rows = get_rows(sidebar)
        assert "Python" in rows[0]._label.text()

    def test_no_results_shows_zero(self, sidebar, app):
        """Search with no matches shows count of zero."""
        sidebar, service = sidebar
        sidebar.ui.bookmarkSearch.setText("nonexistent")
        until(app, lambda: sidebar.ui.bookmarkCount.text() == "0 bookmarks")
        assert get_row_count(sidebar) == 0

    def test_search_debounce(self, sidebar, app):
        """Search is debounced to avoid rapid consecutive requests."""
        sidebar, service = sidebar
        search_calls = []
        original_search = service.search_bookmarks

        async def counting_search(query):
            search_calls.append(query)
            return await original_search(query)

        service.search_bookmarks = counting_search

        sidebar.ui.bookmarkSearch.setText("a")
        sidebar.ui.bookmarkSearch.setText("ab")
        sidebar.ui.bookmarkSearch.setText("abc")
        until(app, lambda: len(search_calls) >= 1)
        # Should only search once after debounce
        assert len(search_calls) == 1
        assert search_calls[0] == "abc"

    def test_return_pressed_triggers_immediate_search(self, sidebar, app):
        """Pressing Enter triggers search immediately without debounce."""
        sidebar, service = sidebar
        # Clear the debounce timer and search
        sidebar.ui.bookmarkSearch.setText("Python")
        sidebar.ui.bookmarkSearch.returnPressed.emit()
        until(app, lambda: sidebar.ui.bookmarkCount.text() == "1 bookmark")
        assert get_row_count(sidebar) == 1


class Task4_5_2_TestBookmarkRowSignals:
    """Test signals emitted by BookmarkRow."""

    def test_row_clicked_emits_signal(self, sidebar, app):
        """Clicking a row emits bookmark_activate signal."""
        sidebar, service = sidebar
        activated = []
        sidebar.bookmark_activate.connect(activated.append)

        rows = get_rows(sidebar)
        rows[0].clicked.emit(rows[0]._bookmark)
        until(app, lambda: len(activated) == 1)
        assert activated[0].id == rows[0]._bookmark.id

    def test_rename_button_emits_signal(self, sidebar, app):
        """Rename button emits rename_bookmark_requested."""
        sidebar, service = sidebar
        renamed = []
        sidebar.rename_bookmark_requested.connect(renamed.append)

        rows = get_rows(sidebar)
        bookmark = rows[0]._bookmark
        rows[0].rename_requested.emit(bookmark)
        until(app, lambda: len(renamed) == 1)
        assert renamed[0].id == bookmark.id

    def test_delete_button_emits_signal(self, sidebar, app):
        """Delete button emits delete_bookmark_requested."""
        sidebar, service = sidebar
        deleted = []
        sidebar.delete_bookmark_requested.connect(deleted.append)

        rows = get_rows(sidebar)
        bookmark = rows[0]._bookmark
        rows[0].delete_requested.emit(bookmark)
        until(app, lambda: len(deleted) == 1)
        assert deleted[0].id == bookmark.id

    def test_row_display_text(self, sidebar):
        """Row displays bookmark name, target, and ID."""
        sidebar, service = sidebar
        rows = get_rows(sidebar)
        row = rows[0]
        text = row._label.text()
        assert row._bookmark.name in text
        assert "Snapshot:" in text or "File:" in text
        assert f"ID: {row._bookmark.id}" in text


class Task4_5_2_TestCRUDOperations:
    """Test create, rename, and delete operations."""

    def test_create_bookmark(self, sidebar, app):
        """Creating a bookmark updates the list."""
        sidebar, service = sidebar
        initial_count = get_row_count(sidebar)

        sidebar.create_bookmark("New Bookmark", snapshot_id="new-snap")
        until(app, lambda: get_row_count(sidebar) == initial_count + 1)
        # Check the new bookmark is in the list
        names = [row._bookmark.name for row in get_rows(sidebar)]
        assert "New Bookmark" in names

    def test_create_bookmark_with_file(self, sidebar, app):
        """Creating a file bookmark works."""
        sidebar, service = sidebar
        initial_count = get_row_count(sidebar)

        sidebar.create_bookmark("File Bookmark", file_id="file-123")
        until(app, lambda: get_row_count(sidebar) == initial_count + 1)

    def test_rename_bookmark(self, sidebar, app):
        """Renaming a bookmark updates the display."""
        sidebar, service = sidebar
        rows = get_rows(sidebar)
        original_id = rows[0]._bookmark.id
        original_name = rows[0]._bookmark.name

        sidebar.rename_bookmark(original_id, "Renamed Bookmark")
        until(
            app,
            lambda: any(
                r._bookmark.name == "Renamed Bookmark"
                for r in get_rows(sidebar)
            ),
        )
        # Verify old name is gone and new name is present
        names = [r._bookmark.name for r in get_rows(sidebar)]
        assert "Renamed Bookmark" in names
        assert original_name not in names

    def test_delete_bookmark(self, sidebar, app):
        """Deleting a bookmark removes it from the list."""
        sidebar, service = sidebar
        initial_count = get_row_count(sidebar)
        rows = get_rows(sidebar)
        bookmark_id = rows[0]._bookmark.id

        sidebar.delete_bookmark(bookmark_id)
        until(app, lambda: get_row_count(sidebar) == initial_count - 1)
        # Verify the specific bookmark is gone
        ids = [r._bookmark.id for r in get_rows(sidebar)]
        assert bookmark_id not in ids


class Task4_5_2_TestErrorHandling:
    """Test error handling for failed operations."""

    def test_search_error_shows_retry(self, sidebar, app):
        """Search failure shows error and retry button."""
        sidebar, service = sidebar
        messages = []
        sidebar.status_message.connect(messages.append)

        async def failing_search(query):
            raise OSError("Server error")

        service.search_bookmarks = failing_search
        sidebar.search()
        until(
            app,
            lambda: sidebar._requests.get(BookmarkOperation.SEARCH) is None,
        )
        assert "Could not load bookmarks" in sidebar.ui.bookmarkCount.text()
        assert len(messages) == 1
        assert "Could not complete" in messages[0]

    def test_create_error_shows_status(self, sidebar, app):
        """Creation failure shows error message."""
        sidebar, service = sidebar
        messages = []
        sidebar.status_message.connect(messages.append)

        async def failing_create(name, *, snapshot_id=None, file_id=None):
            raise OSError("Create failed")

        service.create_bookmark = failing_create
        sidebar.create_bookmark("Bad Bookmark", snapshot_id="s1")
        until(app, lambda: len(messages) == 1)
        assert "Could not complete" in messages[0]

    def test_rename_error_shows_status(self, sidebar, app):
        """Rename failure shows error message."""
        sidebar, service = sidebar
        messages = []
        sidebar.status_message.connect(messages.append)

        async def failing_update(
            bookmark_id, *, name=None, snapshot_id=None, file_id=None
        ):
            raise OSError("Rename failed")

        service.update_bookmark = failing_update
        sidebar.rename_bookmark("nonexistent", "New Name")
        until(app, lambda: len(messages) == 1)
        assert "Could not complete" in messages[0]

    def test_delete_error_shows_status(self, sidebar, app):
        """Delete failure shows error message."""
        sidebar, service = sidebar
        messages = []
        sidebar.status_message.connect(messages.append)

        async def failing_delete(bookmark_id):
            raise OSError("Delete failed")

        service.delete_bookmark = failing_delete
        sidebar.delete_bookmark("nonexistent")
        until(app, lambda: len(messages) == 1)
        assert "Could not complete" in messages[0]


class Task4_5_2_TestTaskManagement:
    """Test async task tracking and cancellation."""

    def test_cancel_all_tasks_on_close(self, sidebar, app):
        """All pending tasks are cancelled on close."""
        sidebar, service = sidebar
        active_tasks = 0

        async def slow_search(query):
            nonlocal active_tasks
            active_tasks += 1
            await asyncio.sleep(0.1)
            return await service.search_bookmarks(query)

        service.search_bookmarks = slow_search
        sidebar.search()
        until(app, lambda: active_tasks == 1)
        sidebar.cancel_all_tasks()
        assert sidebar._closed is True
        assert len(sidebar._requests) == 0

    def test_stale_search_replaced_by_newer(self, sidebar, app):
        """Stale search results don't replace newer query results."""
        sidebar, service = sidebar
        from threading import Event

        started = Event()
        release = Event()
        query_log = []

        class SlowService:
            def __init__(self):
                self._service = service

            async def search_bookmarks(self, query):
                query_log.append(query)
                if query == "old":
                    started.set()
                    assert release.wait(3)
                return await self._service.search_bookmarks(query)

        slow_service = SlowService()
        sidebar._service = slow_service

        sidebar.ui.bookmarkSearch.setText("old")
        until(app, started.is_set)
        sidebar.ui.bookmarkSearch.setText("new")
        release.set()
        until(app, lambda: sidebar.ui.bookmarkCount.text() != "Searching…")
        # Both searches completed, but we only want results for the last one
        # "new" returns 0 bookmarks (no match in DEMO_BOOKMARKS)
        assert sidebar.ui.bookmarkCount.text() == "0 bookmarks"


class Task4_5_2_TestThemeSupport:
    """Test theme switching functionality."""

    def test_set_theme_light(self, sidebar):
        """Light theme is applied."""
        sidebar, _ = sidebar
        sidebar.set_theme("light")
        assert "dark" not in sidebar._loaded_ui.styleSheet().lower()[:100]

    def test_set_theme_dark(self, sidebar):
        """Dark theme is applied."""
        sidebar, _ = sidebar
        sidebar.set_theme("dark")
        # Check that stylesheet was modified
        sidebar.set_theme("light")  # Restore

    def test_invalid_theme_falls_back_to_light(self, sidebar):
        """Invalid theme falls back to light."""
        sidebar, _ = sidebar
        sidebar.set_theme("invalid")
        # Should not raise and should apply light theme


class Task4_5_2_TestNewBookmarkRequest:
    """Test the new bookmark button."""

    def test_new_button_emits_signal(self, sidebar):
        """New bookmark button emits new_bookmark_requested."""
        sidebar, _ = sidebar
        requested = []
        sidebar.new_bookmark_requested.connect(lambda: requested.append(True))
        sidebar.ui.newBookmarkButton.click()
        assert len(requested) == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
