"""Sidebar widget for managing bookmarks with search, create, and rename functionality."""

from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Coroutine, Optional
import asyncio
import logging

from PySide6.QtCore import (
    QFile,
    QDir,
    QIODevice,
    Qt,
    Signal,
    QTimer,
)
from PySide6.QtUiTools import QUiLoader
from PySide6.QtGui import QPainter, QPaintEvent, QMouseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..archive_service import ArchiveService, Bookmark
from ..integration_errors import error_text
from ..themes import stylesheet_for

logger = logging.getLogger(__name__)


class BookmarkOperation(Enum):
    """Identifies the type of request being tracked."""

    SEARCH = "search"
    CREATE = "create"
    RENAME = "rename"
    DELETE = "delete"


class ElidedLabel(QLabel):
    """QLabel that elides text with ellipsis when it exceeds the widget width."""

    def paintEvent(self, event: QPaintEvent):
        metrics = self.fontMetrics()
        width = self.width()

        lines = self.text().splitlines()
        elided_lines = [
            metrics.elidedText(line, Qt.TextElideMode.ElideRight, width)
            for line in lines
        ]
        elided = "\n".join(elided_lines)

        painter = QPainter(self)
        painter.drawText(
            self.contentsRect(),
            self.alignment(),
            elided,
        )


class BookmarkRow(QWidget):
    """
    A single bookmark entry in the sidebar.

    Emits:
        clicked(bookmark): When the row (outside the rename button) is clicked.
        rename_requested(bookmark): When the rename button is clicked.
    """

    clicked = Signal(Bookmark)
    rename_requested = Signal(Bookmark)
    delete_requested = Signal(Bookmark)

    def __init__(self, bookmark: Bookmark, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._bookmark = bookmark
        self.setObjectName("bookmarkRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.setSizePolicy(
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )

        target = (
            f"Snapshot: {bookmark.snapshot_id}"
            if bookmark.snapshot_id
            else f"File: {bookmark.file_id}"
        )
        text = f"{bookmark.name}\n{target}\nID: {bookmark.id}"
        self.setToolTip(text)

        layout = QHBoxLayout(self)

        self._label = ElidedLabel(text)
        self._label.setWordWrap(False)
        self._label.setSizePolicy(
            QSizePolicy.Policy.Minimum,
            QSizePolicy.Policy.Fixed,
        )
        self._label.setMinimumWidth(0)

        rename_button = QPushButton("✎")
        rename_button.setToolTip("Rename bookmark")
        rename_button.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        rename_button.clicked.connect(
            lambda _checked=False: self.rename_requested.emit(self._bookmark)
        )

        delete_button = QPushButton("X")
        delete_button.setToolTip("Delete bookmark")
        delete_button.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        delete_button.clicked.connect(
            lambda _checked=False: self.delete_requested.emit(self._bookmark)
        )

        button_layout = QVBoxLayout()
        button_layout.addWidget(rename_button)
        button_layout.addWidget(delete_button)

        layout.addWidget(self._label)
        layout.addLayout(button_layout)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.clicked.emit(self._bookmark)
        super().mouseReleaseEvent(event)


class BookmarkSidebar(QWidget):
    """
    Sidebar widget for browsing and managing bookmarks.

    Note: Bookmark rows are plain QWidget children of a scroll area; their
    appearance (including the hover highlight) is defined by the
    QWidget#bookmarkRow rules in this widget's own stylesheet.

    Signals:
        bookmark_activate(bookmark): Emitted when user clicks a bookmark
        status_message(str): Emitted for status bar updates
        new_bookmark_requested(): Emitted when user clicks the new bookmark button
        rename_bookmark_requested(bookmark): Emitted when user clicks rename on a bookmark
        bookmarks_updated(): Emitted after successful create/rename operations
    """

    bookmark_activate = Signal(Bookmark)
    status_message = Signal(str)
    new_bookmark_requested = Signal()
    rename_bookmark_requested = Signal(Bookmark)
    delete_bookmark_requested = Signal(Bookmark)
    bookmarks_updated = Signal()

    def __init__(
        self, service: ArchiveService, parent: Optional[QWidget] = None
    ):
        super().__init__(parent)
        self._service = service
        self._closed = False

        # Task tracking
        self._requests: dict[BookmarkOperation, asyncio.Task[Any]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._bookmarks: list[Bookmark] = []

        # Debounce timer for search
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(200)
        self._debounce.timeout.connect(self.search)

        self._setup_ui()
        self._setup_connections()

        # Initial search
        self.search()

    def _setup_ui(self):
        """Load UI from .ui file and store references."""
        source = QFile(str(Path(__file__).with_name("bookmark_sidebar.ui")))
        if not source.open(QIODevice.OpenModeFlag.ReadOnly):
            raise OSError(source.errorString())
        loader = QUiLoader()
        loader.setWorkingDirectory(QDir(str(Path(__file__).parent)))
        try:
            loaded = loader.load(source)
            if loaded is None:
                raise RuntimeError(loader.errorString())
        finally:
            source.close()

        # Store the light stylesheet for theme switching
        self._light_stylesheet = loaded.styleSheet()

        # Add the loaded widget to this widget's layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(loaded)
        self._loaded_ui = loaded

        self.ui = SimpleNamespace(
            **{
                obj.objectName(): obj
                for obj in self.findChildren(QWidget)
                if obj.objectName()
            }
        )

        self.ui.bookmarkList.horizontalScrollBar().setEnabled(False)
        self.ui.retryButton.hide()

    def set_theme(self, mode: str):
        """Apply the specified theme (light or dark)."""
        mode = mode if mode in ("light", "dark") else "light"
        self._loaded_ui.setStyleSheet(
            stylesheet_for(self._light_stylesheet, mode)
        )

    def _setup_connections(self):
        """Connect signals to handlers."""
        self.ui.bookmarkSearch.textChanged.connect(self._schedule_search)
        self.ui.bookmarkSearch.returnPressed.connect(self.search)
        self.ui.newBookmarkButton.clicked.connect(self._on_new_clicked)

    def _start_task(
        self,
        op: BookmarkOperation,
        coroutine: Coroutine[Any, Any, Any],
        on_result: Callable[[asyncio.Task[Any], Any], None],
        on_error: Callable[[asyncio.Task[Any], BaseException], None],
    ) -> asyncio.Task[Any]:
        """Helper to manage async tasks with request tracking."""
        task = asyncio.get_event_loop().create_task(coroutine)
        self._tasks.add(task)
        self._requests[op] = task

        def completed(task: asyncio.Task[Any]) -> None:
            self._tasks.discard(task)
            if task.cancelled():
                return
            error = task.exception()
            if self._closed or self._requests.get(op) != task:
                return
            del self._requests[op]
            if error is not None:
                on_error(task, error)
            else:
                on_result(task, task.result())

        task.add_done_callback(completed)
        return task

    def _cancel_request(self, op: BookmarkOperation):
        """Cancel a specific tracked request if it exists."""
        if op in self._requests:
            self._requests[op].cancel()
            del self._requests[op]

    def _mutation_succeeded(
        self, message: str
    ) -> Callable[[asyncio.Task[Any], Any], None]:
        """Factory for mutation success handlers."""

        def handler(request_id: asyncio.Task[Any], result: Any) -> None:
            self.status_message.emit(message)
            self.search()
            self.bookmarks_updated.emit()

        return handler

    def _mutation_failed(
        self, operation: str
    ) -> Callable[[asyncio.Task[Any], BaseException], None]:
        """Factory for mutation failure handlers."""

        def handler(
            request_id: asyncio.Task[Any], failure: BaseException
        ) -> None:
            self.status_message.emit(error_text(failure))
            logger.debug(f"Bookmark {operation} failed", exc_info=failure)

        return handler

    def _invalidate_search(self):
        """Cancel any pending search."""
        self._cancel_request(BookmarkOperation.SEARCH)
        self.ui.bookmarkList.setEnabled(False)

    def _schedule_search(self):
        """Debounce search input."""
        self._invalidate_search()
        self.ui.bookmarkCount.setText("Searching…")
        self._debounce.start()

    def search(self, *_):
        """Perform bookmark search."""
        if self._closed:
            return
        self._debounce.stop()
        self._invalidate_search()
        self.ui.retryButton.hide()
        self.ui.bookmarkCount.setText("Searching…")

        query = self.ui.bookmarkSearch.text().strip()
        self._start_task(
            BookmarkOperation.SEARCH,
            self._service.search_bookmarks(query),
            self._search_result,
            self._search_error,
        )

    def _clear_rows(self):
        """Remove all bookmark rows from the container layout."""
        layout = self.ui.bookmarkContainer.layout()
        while layout.count():
            item = layout.takeAt(0)
            if widget := item.widget():
                widget.deleteLater()

    def _search_error(self, request_id: asyncio.Task[Any], failure: Exception):
        """Handle search errors."""
        self._bookmarks = []
        self._clear_rows()
        self.ui.bookmarkList.setEnabled(True)
        self.ui.bookmarkCount.setText("Could not load bookmarks")
        self.ui.retryButton.show()
        self.status_message.emit(error_text(failure))
        logger.debug("Bookmark search failed", exc_info=failure)

    def _search_result(
        self, request_id: asyncio.Task[Any], bookmarks: list[Bookmark]
    ):
        """Handle successful search."""
        self._clear_rows()
        self._bookmarks = bookmarks

        for bookmark in self._bookmarks:
            row = BookmarkRow(bookmark, self.ui.bookmarkContainer)
            row.clicked.connect(self._on_row_clicked)
            row.rename_requested.connect(self._on_rename_clicked)
            row.delete_requested.connect(self._on_delete_clicked)
            self.ui.bookmarkContainer.layout().addWidget(row)

        count = len(self._bookmarks)
        self.ui.bookmarkCount.setText(
            f"{count} bookmark{'s' if count != 1 else ''}"
        )
        self.ui.bookmarkList.setEnabled(True)

    def _on_row_clicked(self, bookmark: Optional[Bookmark]):
        """Handle bookmark row click."""
        if bookmark is None:
            return
        self.bookmark_activate.emit(bookmark)

    def _on_new_clicked(self):
        """Handle new bookmark button click."""
        self.new_bookmark_requested.emit()

    def _on_rename_clicked(self, bookmark: Bookmark):
        """Handle rename button click."""
        self.rename_bookmark_requested.emit(bookmark)

    def _on_delete_clicked(self, bookmark: Bookmark):
        """Handle delete button click."""
        self.delete_bookmark_requested.emit(bookmark)

    def create_bookmark(
        self,
        name: str,
        snapshot_id: Optional[str] = None,
        file_id: Optional[str] = None,
    ):
        """
        Create a new bookmark via the service.

        Args:
            name: Bookmark name
            snapshot_id: Optional snapshot ID (for snapshot bookmarks)
            file_id: Optional file ID (for file bookmarks)
        """
        self._start_task(
            BookmarkOperation.CREATE,
            self._service.create_bookmark(
                name, snapshot_id=snapshot_id, file_id=file_id
            ),
            self._mutation_succeeded("Bookmark created"),
            self._mutation_failed("creation"),
        )

    def rename_bookmark(self, bookmark_id: str, new_name: str):
        """
        Rename a bookmark via the service.

        Args:
            bookmark_id: ID of the bookmark to rename
            new_name: New name for the bookmark
        """
        self._start_task(
            BookmarkOperation.RENAME,
            self._service.update_bookmark(bookmark_id, name=new_name),
            self._mutation_succeeded(f"Bookmark renamed: {new_name}"),
            self._mutation_failed("rename"),
        )

    def delete_bookmark(self, bookmark_id: str):
        """
        Delete a bookmark via the service.

        Args:
            bookmark_id: ID of the bookmark to delete
        """
        self._start_task(
            BookmarkOperation.DELETE,
            self._service.delete_bookmark(bookmark_id),
            self._mutation_succeeded("Bookmark deleted"),
            self._mutation_failed("deletion"),
        )

    def cancel_all_tasks(self):
        """Cancel all pending tasks. Call this when closing the main window."""
        for op in list(self._requests):
            self._cancel_request(op)
        for task in tuple(self._tasks):
            task.cancel()
        self._closed = True

    def get_search_input(self) -> QLineEdit:
        """Return the search input widget for external focus management."""
        return self.ui.bookmarkSearch
