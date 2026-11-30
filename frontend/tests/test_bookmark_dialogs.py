"""Tests for bookmark dialog widgets: NewBookmarkDialog and RenameBookmarkDialog."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QRadioButton

from frontend.src.bookmarks.bookmark_dialogs import (
    BookmarkTargetType,
    NewBookmarkDialog,
    RenameBookmarkDialog,
)
from frontend.src.archive_service import Bookmark


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


class TestBookmarkTargetType:
    """Tests for the BookmarkTargetType enum."""

    def test_enum_members(self):
        """Test that enum has expected members."""
        assert BookmarkTargetType.SNAPSHOT is not None
        assert BookmarkTargetType.FILE is not None
        assert len(BookmarkTargetType) == 2


class TestNewBookmarkDialog:
    """Tests for NewBookmarkDialog."""

    def test_initialization_stores_parameters(self, app):
        """Test that constructor stores the expected parameters."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url="https://example.com/page#section",
            page_title="My Page",
        )
        assert dialog._snapshot_id == "snap-123"
        assert dialog._snapshot_url == "https://example.com/page"
        assert dialog._viewer_url == "https://example.com/page#section"
        assert dialog._default_name == "My Page"
        dialog.close()

    def test_default_name_uses_page_title_when_provided(self, app):
        """Test that page_title is used as default name when provided."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            page_title="My Custom Title",
        )
        assert dialog.name_edit.text() == "My Custom Title"
        dialog.close()

    def test_default_name_falls_back_to_snapshot_url(self, app):
        """Test that snapshot_url is used when page_title is None."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            page_title=None,
        )
        assert dialog.name_edit.text() == "https://example.com/page"
        dialog.close()

    def test_default_name_text_is_selected(self, app):
        """Test that the default text in name field is selected."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            page_title="Default Name",
        )
        # Verify the text is selected (selectedText equals the full text)
        assert dialog.name_edit.selectedText() == "Default Name"
        dialog.close()

    def test_snapshot_radio_checked_by_default(self, app):
        """Test that snapshot radio button is checked by default."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
        )
        assert dialog.snapshot_radio.isChecked() is True
        assert dialog.file_radio.isChecked() is False
        dialog.close()

    def test_get_target_type_returns_snapshot_by_default(self, app):
        """Test that get_target_type returns SNAPSHOT by default."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
        )
        assert dialog.get_target_type() == BookmarkTargetType.SNAPSHOT
        dialog.close()

    def test_get_target_type_returns_file_when_selected(self, app):
        """Test that get_target_type returns FILE when file radio selected."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url="https://example.com/page#section",
        )
        dialog.file_radio.setChecked(True)
        assert dialog.get_target_type() == BookmarkTargetType.FILE
        dialog.close()

    def test_get_target_id_returns_snapshot_id_for_snapshot(self, app):
        """Test that get_target_id returns snapshot_id for snapshot type."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
        )
        dialog.snapshot_radio.setChecked(True)
        assert dialog.get_target_id() == "snap-123"
        dialog.close()

    def test_get_target_id_returns_viewer_url_for_file(self, app):
        """Test that get_target_id returns viewer_url for file type."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url="https://example.com/page#section",
        )
        dialog.file_radio.setChecked(True)
        assert dialog.get_target_id() == "https://example.com/page#section"
        dialog.close()

    def test_get_target_id_returns_empty_string_when_no_viewer_url(self, app):
        """Test that get_target_id returns empty string if viewer_url is None."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url=None,
        )
        # Force file type even though it shouldn't be available
        dialog.file_radio.setChecked(True)
        assert dialog.get_target_id() == ""
        dialog.close()

    def test_get_name_returns_stripped_text(self, app):
        """Test that get_name returns text with whitespace stripped."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            page_title="  My Bookmark  ",
        )
        assert dialog.get_name() == "My Bookmark"
        dialog.close()

    def test_get_name_returns_empty_string_when_blank(self, app):
        """Test that get_name returns empty string for whitespace only."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            page_title="   ",
        )
        assert dialog.get_name() == ""
        dialog.close()

    def test_file_radio_disabled_when_no_viewer_url(self, app):
        """Test that file radio is disabled when viewer_url is None."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url=None,
        )
        assert dialog.file_radio.isEnabled() is False
        assert dialog.snapshot_radio.isEnabled() is True
        dialog.close()

    def test_file_radio_enabled_when_viewer_url_present(self, app):
        """Test that file radio is enabled when viewer_url is provided."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url="https://example.com/page#section",
        )
        assert dialog.file_radio.isEnabled() is True
        dialog.close()

    def test_file_radio_behavior_with_snapshot_toggle(self, app):
        """Test that file radio toggling behavior matches implementation."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url="https://example.com/page#section",
        )
        # Initially file radio should be enabled
        assert dialog.file_radio.isEnabled() is True
        # Snapshot is checked by default, so deselecting it triggers the toggled signal
        dialog.snapshot_radio.setChecked(False)
        # The toggled signal handler sets file_radio enabled = not checked
        # When snapshot is unchecked (False), file_radio becomes enabled (True)
        assert dialog.file_radio.isEnabled() is True
        # Now select file radio to verify it works
        dialog.file_radio.setChecked(True)
        assert dialog.file_radio.isChecked() is True
        dialog.close()

    def test_accept_reject_dialog_codes(self, app):
        """Test that accept/reject methods work correctly."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
        )
        # Set result manually and check it works
        dialog.accept()
        assert dialog.result() == 1  # QDialog.DialogCode.Accepted
        dialog.close()

    def test_window_title_set(self, app):
        """Test that window title is set correctly."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
        )
        assert dialog.windowTitle() == "New Bookmark"
        dialog.close()


class TestRenameBookmarkDialog:
    """Tests for RenameBookmarkDialog."""

    def test_initialization_stores_bookmark(self, app):
        """Test that constructor stores the bookmark object."""
        bookmark = Bookmark(id="bm-123", name="Original Name", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        assert dialog._bookmark == bookmark
        dialog.close()

    def test_default_name_from_bookmark(self, app):
        """Test that name field is pre-populated with bookmark name."""
        bookmark = Bookmark(id="bm-123", name="Original Name", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        assert dialog.name_edit.text() == "Original Name"
        dialog.close()

    def test_default_name_text_is_selected(self, app):
        """Test that the default text is selected."""
        bookmark = Bookmark(id="bm-123", name="Original Name", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        assert dialog.name_edit.selectedText() == "Original Name"
        dialog.close()

    def test_get_new_name_returns_stripped_text(self, app):
        """Test that get_new_name strips whitespace."""
        bookmark = Bookmark(id="bm-123", name="  Original  ", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        assert dialog.get_new_name() == "Original"
        dialog.close()

    def test_get_new_name_returns_empty_when_blank(self, app):
        """Test that get_new_name returns empty string for whitespace only."""
        bookmark = Bookmark(id="bm-123", name="   ", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        assert dialog.get_new_name() == ""
        dialog.close()

    def test_window_title_set(self, app):
        """Test that window title is set correctly."""
        bookmark = Bookmark(id="bm-123", name="Test", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        assert dialog.windowTitle() == "Rename Bookmark"
        dialog.close()

    def test_accept_reject_dialog_codes(self, app):
        """Test that accept/reject methods work correctly."""
        bookmark = Bookmark(id="bm-123", name="Test", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        dialog.accept()
        assert dialog.result() == 1  # QDialog.DialogCode.Accepted
        dialog.close()

    def test_name_edit_is_qlineedit(self, app):
        """Test that name_edit is a QLineEdit widget."""
        bookmark = Bookmark(id="bm-123", name="Test", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        assert isinstance(dialog.name_edit, QLineEdit)
        dialog.close()


class TestIntegration:
    """Integration tests combining both dialog types."""

    def test_rename_preserves_id(self, app):
        """Test that renaming a bookmark keeps the original ID."""
        bookmark = Bookmark(id="bm-123", name="Old Name", snapshot_id="snap-1")
        dialog = RenameBookmarkDialog(bookmark)
        # Simulate rename
        dialog.name_edit.setText("New Name")
        assert dialog.get_new_name() == "New Name"
        assert dialog._bookmark.id == "bm-123"
        dialog.close()

    def test_new_dialog_file_target_returns_url(self, app):
        """Test file target returns viewer URL for later resolution."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url="https://example.com/page#anchor",
        )
        dialog.file_radio.setChecked(True)
        assert dialog.get_target_id() == "https://example.com/page#anchor"
        assert dialog.get_target_type() == BookmarkTargetType.FILE
        dialog.close()

    def test_new_dialog_snapshot_target_ignores_viewer(self, app):
        """Test snapshot target ignores viewer URL."""
        dialog = NewBookmarkDialog(
            snapshot_id="snap-123",
            snapshot_url="https://example.com/page",
            viewer_url="https://example.com/page#anchor",
        )
        dialog.snapshot_radio.setChecked(True)
        assert dialog.get_target_id() == "snap-123"
        assert dialog.get_target_type() == BookmarkTargetType.SNAPSHOT
        dialog.close()
