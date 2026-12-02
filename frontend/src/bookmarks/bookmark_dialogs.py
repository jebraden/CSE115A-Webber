"""Dialog classes for bookmark creation and renaming."""

from typing import Optional
from enum import Enum, auto

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..archive_service import Bookmark, ArchiveService


class BookmarkTargetType(Enum):
    SNAPSHOT = auto()
    FILE = auto()


class NewBookmarkDialog(QDialog):
    """
    Dialog for creating a new bookmark for the active archive.

    Usage:
        dialog = NewBookmarkDialog(snapshot, viewer, parent=window)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name = dialog.get_name()
            target_type = dialog.get_target_type()  # "snapshot" or "file"
            target_id = dialog.get_target_id()
            # Pass to service to create bookmark
    """

    def __init__(
        self,
        snapshot_id: str,
        snapshot_url: str,
        viewer_url: Optional[str] = None,
        page_title: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ):
        """
        Initialize the dialog.

        Args:
            snapshot_id: ID of the current snapshot
            snapshot_url: URL of the current snapshot
            viewer_url: Optional current URL from the web viewer (for file bookmarks)
            page_title: Optional page title for default bookmark name
            parent: Parent widget
        """
        super().__init__(parent)
        self._snapshot_id = snapshot_id
        self._snapshot_url = snapshot_url
        self._viewer_url = viewer_url
        self._default_name = page_title or snapshot_url
        self._setup_ui()

    def _setup_ui(self):
        self.setWindowTitle("New Bookmark")
        layout = QVBoxLayout(self)

        # Name field
        layout.addWidget(QLabel("Name:"))
        self.name_edit = QLineEdit(self._default_name)
        self.name_edit.selectAll()
        layout.addWidget(self.name_edit)

        # Type selector
        layout.addWidget(QLabel("Bookmark type:"))
        type_layout = QHBoxLayout()
        self.snapshot_radio = QRadioButton("Snapshot (entire archive)")
        self.snapshot_radio.setChecked(True)
        self.file_radio = QRadioButton("File (current page)")
        type_layout.addWidget(self.snapshot_radio)
        type_layout.addWidget(self.file_radio)
        layout.addLayout(type_layout)

        # Enable/disable file radio based on viewer availability
        if self._viewer_url is None:
            self.file_radio.setEnabled(False)

        # Buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        # Update file radio state when snapshot radio is selected
        # Capture file_radio directly to avoid circular reference through self
        file_radio = self.file_radio
        self.snapshot_radio.toggled.connect(
            lambda checked: file_radio.setEnabled(not checked)
        )

    def get_name(self) -> str:
        """Return the bookmark name entered by the user."""
        return self.name_edit.text().strip()

    def get_target_type(self) -> BookmarkTargetType:
        """
        Return the target type: "snapshot" or "file".
        """
        return (
            BookmarkTargetType.SNAPSHOT
            if self.snapshot_radio.isChecked()
            else BookmarkTargetType.FILE
        )

    def get_target_id(self) -> str:
        """
        Return the target ID (snapshot_id or file_id).
        For snapshot bookmarks, returns snapshot_id.
        For file bookmarks, returns the viewer URL for later resolution.
        """
        if self.get_target_type() == BookmarkTargetType.SNAPSHOT:
            return self._snapshot_id
        return self._viewer_url or ""


class RenameBookmarkDialog(QDialog):
    """
    Dialog for renaming an existing bookmark.

    Usage:
        dialog = RenameBookmarkDialog(bookmark, parent=window)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_name = dialog.get_new_name()
            # Pass to service to update bookmark
    """

    def __init__(self, bookmark: Bookmark, parent: Optional[QWidget] = None):
        """
        Initialize the dialog.

        Args:
            bookmark: The bookmark object being renamed
            parent: Parent widget
        """
        super().__init__(parent)
        self._bookmark = bookmark
        self._setup_ui()

    def _setup_ui(self):
        self.setWindowTitle("Rename Bookmark")
        layout = QVBoxLayout(self)

        # Name field
        layout.addWidget(QLabel("Name:"))
        self.name_edit = QLineEdit(self._bookmark.name)
        self.name_edit.selectAll()
        layout.addWidget(self.name_edit)

        # Buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_new_name(self) -> str:
        """Return the new bookmark name entered by the user."""
        return self.name_edit.text().strip()
