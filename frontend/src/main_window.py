"""Central UI with injected archive services and QtAsyncio-owned UI tasks."""

from pathlib import Path
from types import SimpleNamespace
from typing import Optional
from urllib.parse import urlsplit
import asyncio
import logging
import functools

from PySide6.QtCore import (
    QFile,
    QDir,
    QEvent,
    QIODevice,
    QSize,
    QSignalBlocker,
    Qt,
    Signal,
    QSettings,
    QTimer,
    QPointF,
)
from PySide6.QtGui import QKeySequence, QShortcut, QIcon, QColor, QFont
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QLabel,
    QListWidgetItem,
    QApplication,
    QMainWindow,
    QToolButton,
    QWidget,
    QSpinBox,
    QTabBar,
    QStackedWidget,
    QGraphicsDropShadowEffect,
    QVBoxLayout,
    QLineEdit,
    QComboBox,
    QListView,
    QStyleFactory,
    QProxyStyle,
    QStyle,
    QFrame,
    QFontDialog,
    QDialog,
    QDialogButtonBox,
    QPushButton,
    QProgressBar,
    QFileDialog,
    QMessageBox,
    QVBoxLayout,
)

from .archive_viewer import ArchiveViewer
from .archive_service import ArchiveServiceBase, ArchiveDocument, FileInfo
from .bookmarks.bookmark_sidebar import BookmarkSidebar
from .calendar.calendar import CalendarView
from .bookmarks.bookmark_dialogs import (
    NewBookmarkDialog,
    RenameBookmarkDialog,
    BookmarkTargetType,
)
from .themes import (
    BUTTON_CHARCOAL,
    BUTTON_GRAY_BORDER,
    DARK_SAGE,
    LIGHT_GREEN,
    LIGHT_MOSS,
    OFF_WHITE,
    OLIVE,
    PALE_SAGE,
    SAGE,
    WARM_GRAY_BORDER,
    stylesheet_for,
)
from .viewing import DEFAULTS, normalize_preferences
from .fonts import FontLibrary
from .integration_errors import error_text, snapshot_id
from .api import ArchiveCancelledError

logger = logging.getLogger(__name__)


class _CompositionLineEdit(QLineEdit):
    """Keep IME pre-edit native and filter only after a candidate is committed."""

    compositionFinished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_composing = False
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setInputMethodHints(Qt.InputMethodHint.ImhNone)

    def inputMethodEvent(self, event):
        was_composing = self.is_composing
        self.is_composing = bool(event.preeditString()) or bool(event.commitString())
        super().inputMethodEvent(event)
        self.is_composing = bool(event.preeditString())
        if was_composing or event.commitString():
            if not self.is_composing:
                self.compositionFinished.emit()


class _OptionsStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_ComboBox_Popup:
            return 0
        return super().styleHint(hint, option, widget, returnData)


class _SettingsComboBox(QComboBox):
    """Use a single painted popup surface, independent of native Qt themes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._options_style = _OptionsStyle(QStyleFactory.create("Fusion"))
        self._options_style.setParent(self)
        self.setStyle(self._options_style)
        view = QListView(self)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setView(view)
        self.view().window().setObjectName("settingsOptionsPopup")


class _TabStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_Widget_Animate:
            return 0
        return super().styleHint(hint, option, widget, returnData)


class _ArchiveTabBar(QTabBar):
    """Keep a dragged tab inside the tab strip instead of clipping it outside."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drag_offset = None
        self._drag_width = 0
        self._drag_start = None
        self._tab_style = _TabStyle(QStyleFactory.create("Fusion"))
        self._tab_style.setParent(self)
        self.setStyle(self._tab_style)

    def mousePressEvent(self, event):
        index = self.tabAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and index >= 0:
            rect = self.tabRect(index)
            self._drag_offset = event.position().x() - rect.left()
            self._drag_width = rect.width()
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._drag_offset is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and self.count()
        ):
            # Native tab sliding animates the painted border separately from
            # the label/child widgets on some styles. Reorder the complete tab
            # synchronously instead of entering that native animation path.
            if (
                event.position().toPoint() - self._drag_start
            ).manhattanLength() < QApplication.startDragDistance():
                event.accept()
                return
            left = max(0, self.tabRect(0).left())
            right = min(self.width(), self.tabRect(self.count() - 1).right() + 1)
            x = min(max(event.position().x(), left), right - 1)
            y = min(max(event.position().y(), 0), self.height() - 1)
            target = self.tabAt(QPointF(x, y).toPoint())
            current = self.currentIndex()
            if target >= 0 and target != current:
                center = self.tabRect(target).center().x()
                if (target > current and x >= center) or (
                    target < current and x <= center
                ):
                    self.moveTab(current, target)
                    self.setCurrentIndex(target)
                    self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._drag_offset = None


class _NumericInput(QSpinBox):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        # macOS styles can leave a one-pixel edit field when native spin arrows
        # are hidden. The adjacent minus/plus buttons own those actions here.
        self._fit_editor()

    def _fit_editor(self):
        self.lineEdit().setGeometry(self.rect().adjusted(10, 1, -10, -1))

    def event(self, event):
        result = super().event(event)
        if event.type() in (
            QEvent.Type.StyleChange,
            QEvent.Type.Show,
            QEvent.Type.PolishRequest,
            QEvent.Type.LayoutRequest,
        ):
            QTimer.singleShot(0, self._fit_editor)
            QTimer.singleShot(50, self._fit_editor)
        return result


class _TabCloseButton(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("tabCloseButton")
        self.setFixedSize(22, 22)
        self.setIconSize(QSize(14, 14))
        self.setToolTip("Close archive")
        self._hover_shadow = QGraphicsDropShadowEffect(self)
        self._hover_shadow.setBlurRadius(9)
        self._hover_shadow.setOffset(0, 1)
        self._hover_shadow.setColor(QColor(0, 0, 0, 48))
        self._hover_shadow.setEnabled(False)
        self.setGraphicsEffect(self._hover_shadow)

    def enterEvent(self, event):
        self._hover_shadow.setEnabled(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_shadow.setEnabled(False)
        super().leaveEvent(event)


class _WindowLoader(QUiLoader):
    def __init__(self, window):
        super().__init__()
        self.window = window

    def createWidget(self, class_name, parent=None, name=""):
        if parent is None and class_name == "QMainWindow":
            self.window.setObjectName(name)
            return self.window
        if class_name in ("QLineEdit", "QComboBox"):
            widget = (
                _CompositionLineEdit if class_name == "QLineEdit" else _SettingsComboBox
            )(parent)
            widget.setObjectName(name)
            return widget
        if class_name == "QSpinBox":
            widget = _NumericInput(parent)
            widget.setObjectName(name)
            return widget
        return super().createWidget(class_name, parent, name)


class MainWindow(QMainWindow):
    snapshot_requested = Signal(object)
    capture_requested = Signal(str)

    def __init__(
        self,
        service: ArchiveServiceBase,
        *,
        demo=False,
        settings=None,
        debounce_ms=200,
        statistics_api=None,
    ):
        super().__init__()
        self.settings = (
            settings if settings is not None else QSettings("Webber", "Webber")
        )
        self._service = service
        self._capture = self._cancel_request = None
        self._closed = False
        self._search_request = self._capture_request = None
        self._delete_request = None
        self._bookmark_nav_request = None
        self._bookmark_create_request = None
        self._document_requests = {}
        self._tasks = set()
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(debounce_ms)
        self._debounce.timeout.connect(self.search)
        self._snapshot = None
        self._snapshots = []
        self._windows = {}
        self._hover_item = None
        self._snapshot_range_anchor = None
        self._shift_clicked_snapshot = False
        source = QFile(str(Path(__file__).with_name("ui") / "main_window.ui"))
        if not source.open(QIODevice.OpenModeFlag.ReadOnly):
            raise OSError(source.errorString())
        loader = _WindowLoader(self)
        loader.setWorkingDirectory(QDir(str(Path(__file__).with_name("ui"))))
        try:
            if loader.load(source) is None:
                raise RuntimeError(loader.errorString())
        finally:
            source.close()
        self.ui = SimpleNamespace(
            **{
                obj.objectName(): obj
                for obj in self.findChildren(QWidget)
                if obj.objectName()
            }
        )
        u = self.ui
        # Hide initial components
        u.capturePanel.hide()
        u.captureOptionsPanel.hide()

        # Embed task 2.4.1 in the existing navigation instead of a separate window.
        self.statistics_widget = None
        statistics_layout = u.statisticsContents.layout()
        demo_statistics = demo and statistics_api is None
        if demo_statistics:
            from .statistics.mock_api import MockWebberAPI

            statistics_api = MockWebberAPI()
        if statistics_api is not None:
            from .statistics.statistics import StatisticsWidget

            self.statistics_widget = StatisticsWidget(statistics_api, u.statisticsContents)
            statistics_layout.addWidget(self.statistics_widget)
            u.statisticsScrollArea.installEventFilter(self)
        else:
            statistics_layout.addWidget(
                QLabel(
                    "Statistics are unavailable until the backend is connected.",
                    u.statisticsContents,
                )
            )
        self._light_stylesheet = self.styleSheet()
        self.setStyleSheet(stylesheet_for(self._light_stylesheet, "light"))
        self.viewer = ArchiveViewer(u.webViewHost)
        u.webViewLayout = u.webViewHost.layout()
        u.designerViewerPlaceholder.hide()
        self._browser_pages = QStackedWidget(u.webViewHost)
        u.webViewLayout.addWidget(self._browser_pages)
        self._idle_viewer = self.viewer
        self._browser_pages.addWidget(self._idle_viewer)
        self._tabs = {}
        self._active_tab_id = None
        self.tab_bar = _ArchiveTabBar(u.archiveTabsHost)
        self.tab_bar.setAccessibleName("Open archives")
        self.tab_bar.setTabsClosable(False)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setMinimumWidth(0)
        u.archiveTabsHost.layout().addWidget(self.tab_bar)
        u.archiveTabsHost.layout().setAlignment(
            self.tab_bar, Qt.AlignmentFlag.AlignLeft
        )
        self.tab_bar.currentChanged.connect(self._activate_tab)
        self.tab_bar.tabCloseRequested.connect(self.close_tab)
        self._close_tab_shortcut = QShortcut(
            QKeySequence(QKeySequence.StandardKey.Close), self
        )
        self._close_tab_shortcut.activated.connect(
            lambda: self.close_tab(self.tab_bar.currentIndex())
        )
        self._sidebar_sizes = [285, 835]
        u.workspaceSplitter.setSizes(self._sidebar_sizes)
        u.sidebarToggle.toggled.connect(self.set_sidebar_visible)
        u.workspaceSplitter.setStretchFactor(0, 0)
        u.workspaceSplitter.setStretchFactor(1, 1)
        u.snapshotList.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        u.snapshotList.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        u.snapshotList.setHorizontalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self._navigation = QButtonGroup(self)
        self._navigation.setExclusive(True)
        self._navigation.addButton(u.archivesButton)
        self._navigation.addButton(u.calendarButton)
        self._navigation.addButton(u.statisticsButton)
        self._navigation.addButton(u.settingsButton)
        self._themes = QButtonGroup(self)
        self._themes.setExclusive(True)
        self._themes.addButton(u.lightModeButton)
        self._themes.addButton(u.darkModeButton)
        u.lightModeButton.clicked.connect(lambda: self.set_theme("light"))
        u.darkModeButton.clicked.connect(lambda: self.set_theme("dark"))
        u.settingsButton.clicked.connect(
            lambda: u.mainStack.setCurrentWidget(u.settingsPage)
        )
        self._content_modes = QButtonGroup(self)
        self._content_modes.setExclusive(True)
        self._content_modes.addButton(u.pageButton)
        self._content_modes.addButton(u.rawButton)
        u.archivesButton.clicked.connect(
            lambda: u.mainStack.setCurrentWidget(u.archivesPage)
        )
        u.calendarButton.clicked.connect(
            lambda: u.mainStack.setCurrentWidget(u.calendarPage)
        )
        u.statisticsButton.clicked.connect(
            lambda: u.mainStack.setCurrentWidget(u.statisticsPage)
        )
        self._default_minimum_height = self.minimumHeight()
        u.mainStack.currentChanged.connect(self._update_main_page)
        u.savePageButton.toggled.connect(self._focus_capture)
        u.cancelCaptureButton.clicked.connect(self.cancel_capture)
        u.captureButton.clicked.connect(self.request_capture)
        u.urlInput.returnPressed.connect(self.request_capture)
        u.searchInput.textChanged.connect(self._schedule_search)
        u.searchInput.returnPressed.connect(self.search)
        self.retry_search_button = QPushButton(
            "Retry search", u.sidebarArchivesPage
        )
        self.retry_search_button.clicked.connect(self.search)
        self.retry_search_button.hide()
        archive_layout = u.sidebarArchivesPage.layout()
        archive_layout.insertWidget(
            archive_layout.indexOf(u.snapshotList), self.retry_search_button
        )

        # Initialize bookmark sidebar widget
        self._bookmark_sidebar = BookmarkSidebar(self._service)
        self._bookmark_sidebar.bookmark_activate.connect(
            self._navigate_to_bookmark
        )
        self._bookmark_sidebar.status_message.connect(
            self.statusBar().showMessage
        )
        self._bookmark_sidebar.new_bookmark_requested.connect(
            self._request_new_bookmark
        )
        self._bookmark_sidebar.rename_bookmark_requested.connect(
            self._rename_bookmark_dialog
        )
        self._bookmark_sidebar.delete_bookmark_requested.connect(
            self._delete_bookmark_dialog
        )
        u.sidebarStack.addWidget(self._bookmark_sidebar)

        # Initialize calendar view widget
        self._calendar_view = CalendarView(self._service)
        self._calendar_view.snapshot_opened.connect(
            self._on_calendar_snapshot_opened
        )
        calendar_layout = QVBoxLayout(u.calendarPage)
        calendar_layout.setContentsMargins(0, 0, 0, 0)
        calendar_layout.addWidget(self._calendar_view)

        self.capture_progress = QProgressBar(u.sidebarArchivesPage)
        self.capture_progress.setRange(0, 0)
        self.capture_progress.hide()
        u.capturePanel.layout().addWidget(self.capture_progress)
        u.captureStatus.setTextFormat(Qt.TextFormat.PlainText)
        u.urlInput.textChanged.connect(self._capture_input_changed)
        u.captureOptionsButton.toggled.connect(
            u.captureOptionsPanel.setVisible
        )
        u.captureOptionsButton.toggled.connect(
            lambda expanded: u.captureOptionsButton.setArrowType(
                Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
            )
        )
        u.crawlEnabledCheck.toggled.connect(u.crawlFields.setEnabled)
        u.crawlEnabledCheck.toggled.connect(self._capture_input_changed)
        u.crawlDepthInput.valueChanged.connect(self._capture_input_changed)
        u.crawlSameDomainCheck.toggled.connect(self._capture_input_changed)
        u.searchInput.compositionFinished.connect(self.search)
        self._update_main_page()
        u.snapshotList.currentItemChanged.connect(self._select_item)
        u.snapshotList.itemChanged.connect(self._snapshot_check_changed)
        u.selectSnapshotsButton.toggled.connect(
            self._set_snapshot_selection_mode
        )
        u.deleteSnapshotsButton.clicked.connect(self._delete_checked_snapshots)
        self._delete_snapshot_shortcut = QShortcut(
            QKeySequence(Qt.Key.Key_Backspace), u.snapshotList
        )
        self._delete_snapshot_shortcut.setContext(
            Qt.ShortcutContext.WidgetShortcut
        )
        self._delete_snapshot_shortcut.setAutoRepeat(False)
        self._delete_snapshot_shortcut.activated.connect(
            self._delete_snapshots_from_shortcut
        )
        u.pageButton.clicked.connect(self._show_content)
        u.rawButton.clicked.connect(self._show_content)
        u.openWindowButton.clicked.connect(
            lambda: self.open_in_window(self._snapshot)
        )
        u.exportButton.clicked.connect(
            lambda: self.open_file_browser_dialog("ALL")
        )
        self.exportButton = u.exportButton

        u.exportSnapButton.clicked.connect(
            lambda: self.open_file_browser_dialog(self.current_snapshot())
        )
        self.exportSnapButton = u.exportSnapButton

        self.popout = QToolButton(u.snapshotList.viewport())
        self.popout.setText("↗")
        self.popout.setToolTip("Open in new window")
        self.popout.setAccessibleName("Open archive in new window")
        self.popout.setFixedSize(28, 28)
        self.popout.hide()
        self.popout.clicked.connect(self._popout_hovered)
        u.snapshotList.itemEntered.connect(self._position_popout)
        u.snapshotList.viewport().installEventFilter(self)
        u.snapshotList.installEventFilter(self)
        u.snapshotList.verticalScrollBar().valueChanged.connect(
            lambda: self.popout.hide()
        )
        self._popout_shortcut = QShortcut(QKeySequence("Ctrl+Shift+O"), self)
        self._popout_shortcut.activated.connect(
            lambda: self.open_in_window(self._snapshot)
        )
        u.previewLabel = QLabel("Sample archives" if demo else "Local archives")
        u.previewLabel.setObjectName("previewLabel")
        self.statusBar().addPermanentWidget(u.previewLabel)
        if demo_statistics:
            self.statistics_sample_label = QLabel("Statistics: sample data")
            self.statistics_sample_label.setObjectName("statisticsSampleLabel")
            self.statusBar().addPermanentWidget(self.statistics_sample_label)
        else:
            self.statistics_sample_label = None
        self.set_theme(self.settings.value("appearance/theme", "light"), persist=False)
        self._viewing_controls = {
            "zoom": u.pageZoomInput,
            "text_size": u.textSizeInput,
            "font": u.fontCombo,
            "spacing": u.lineSpacingCombo,
        }
        self._font_library = FontLibrary(self.settings)
        for family in self._font_library.families():
            if u.fontCombo.findText(family) < 0:
                u.fontCombo.addItem(family)
        self._font_details = self.settings.value("viewing/font_details", "")
        saved = normalize_preferences(
            {
                key: self.settings.value("viewing/" + key, default)
                for key, default in DEFAULTS.items()
            }
        )
        if u.fontCombo.findText(saved["font"]) < 0:
            u.fontCombo.addItem(saved["font"])
        for key, combo in self._viewing_controls.items():
            self._set_control_value(combo, saved[key])
            signal = (
                combo.valueChanged
                if isinstance(combo, QSpinBox)
                else combo.currentTextChanged
            )
            signal.connect(self.update_viewing_preferences)
        for spin, decrease, increase in (
            (u.pageZoomInput, u.zoomDecrease, u.zoomIncrease),
            (u.textSizeInput, u.textSizeDecrease, u.textSizeIncrease),
            (u.crawlDepthInput, u.crawlDepthDecrease, u.crawlDepthIncrease),
        ):
            decrease.clicked.connect(spin.stepDown)
            increase.clicked.connect(spin.stepUp)
            spin.valueChanged.connect(self._update_stepper_buttons)

        # Sidebar tabs
        for button, page in (
            (u.sidebarArchivesButton, u.sidebarArchivesPage),
            (u.sidebarBookmarksButton, self._bookmark_sidebar),
        ):
            button.clicked.connect(
                functools.partial(u.sidebarStack.setCurrentWidget, page)
            )

        self._update_stepper_buttons()
        u.addFontButton.clicked.connect(self.choose_reading_font)
        u.fontCombo.currentTextChanged.connect(self._clear_font_details)
        u.resetSettingsButton.clicked.connect(self.reset_all_settings)
        self.update_viewing_preferences(persist=False)
        self.search()

    def _update_main_page(self):
        u = self.ui
        page = u.mainStack.currentWidget()
        on_archives = page is u.archivesPage
        if not on_archives:
            u.savePageButton.setChecked(False)
        u.savePageButton.setVisible(on_archives)
        self.setMinimumHeight(
            280 if page is u.statisticsPage else self._default_minimum_height
        )

    def _start_task(self, coroutine, on_result, on_error):
        task = asyncio.get_event_loop().create_task(coroutine)
        self._tasks.add(task)

        def completed(task):
            self._tasks.discard(task)
            if task.cancelled():
                return
            error = task.exception()
            if self._closed:
                return
            if error is not None:
                on_error(task, error)
            else:
                on_result(task, task.result())

        task.add_done_callback(completed)
        return task

    def set_sidebar_visible(self, visible):
        u = self.ui
        if visible:
            u.sidebar.show()
            u.workspaceSplitter.setSizes(self._sidebar_sizes)
        else:
            sizes = u.workspaceSplitter.sizes()
            if sizes[0] > 0:
                self._sidebar_sizes = sizes
            self.popout.hide()
            u.sidebar.hide()
        u.sidebarToggle.setToolTip(
            "Hide sidebar" if visible else "Show sidebar"
        )

    @staticmethod
    def _control_value(control):
        return (
            f"{control.value()}{control.suffix()}"
            if isinstance(control, QSpinBox)
            else control.currentText()
        )

    @staticmethod
    def _set_control_value(control, value):
        if isinstance(control, QSpinBox):
            control.setValue(int(value.replace(control.suffix(), "").strip()))
        else:
            control.setCurrentText(value)

    def _update_stepper_buttons(self, *_args):
        u = self.ui
        for spin, decrease, increase in (
            (u.pageZoomInput, u.zoomDecrease, u.zoomIncrease),
            (u.textSizeInput, u.textSizeDecrease, u.textSizeIncrease),
            (u.crawlDepthInput, u.crawlDepthDecrease, u.crawlDepthIncrease),
        ):
            decrease.setEnabled(spin.value() > spin.minimum())
            increase.setEnabled(spin.value() < spin.maximum())

    def _clear_font_details(self):
        self._font_details = ""
        self.settings.remove("viewing/font_details")
        self.update_viewing_preferences()

    def choose_reading_font(self):
        current = QFont()
        if not self._font_details or not current.fromString(self._font_details):
            generic = {
                "Sans serif": "sans-serif",
                "Serif": "serif",
                "Monospace": "monospace",
            }
            current.setFamily(
                generic.get(
                    self.ui.fontCombo.currentText(), self.ui.fontCombo.currentText()
                )
            )
        current.setPointSize(self.ui.textSizeInput.value())
        dialog = QFontDialog(current, self)
        # macOS's native font panel has no accept button. Use Qt's complete
        # dialog so adding a saved dropdown entry is an explicit action.
        dialog.setOption(QFontDialog.FontDialogOption.DontUseNativeDialog, True)
        dialog.setWindowTitle("Add font to Webber")
        buttons = dialog.findChild(QDialogButtonBox)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add font")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater()
            return
        font = dialog.selectedFont()
        dialog.deleteLater()
        size = min(
            max(font.pointSize(), self.ui.textSizeInput.minimum()),
            self.ui.textSizeInput.maximum(),
        )
        font.setPointSize(size)
        self.ui.fontCombo.blockSignals(True)
        if self.ui.fontCombo.findText(font.family()) < 0:
            self.ui.fontCombo.addItem(font.family())
        self.ui.fontCombo.setCurrentText(font.family())
        self.ui.fontCombo.blockSignals(False)
        self.ui.textSizeInput.blockSignals(True)
        self.ui.textSizeInput.setValue(size)
        self.ui.textSizeInput.blockSignals(False)
        self._font_library.remember(font.family())
        self._font_details = font.toString()
        self._update_stepper_buttons()
        self.update_viewing_preferences()

    def update_viewing_preferences(self, *_args, persist=True):
        values = {
            key: self._control_value(combo)
            for key, combo in self._viewing_controls.items()
        }
        if self._font_details:
            values["font_details"] = self._font_details
        self.viewing_preferences = normalize_preferences(values)
        self._idle_viewer.apply_viewing_preferences(self.viewing_preferences)
        for tab in self._tabs.values():
            tab["viewer"].apply_viewing_preferences(self.viewing_preferences)
        for window in self._windows.values():
            window.centralWidget().apply_viewing_preferences(
                self.viewing_preferences
            )
        if persist:
            for key, value in self.viewing_preferences.items():
                self.settings.setValue("viewing/" + key, value)
            self.settings.sync()

    def reset_viewing_preferences(self):
        self._font_details = ""
        self.settings.remove("viewing/font_details")
        for key, combo in self._viewing_controls.items():
            combo.blockSignals(True)
            self._set_control_value(combo, DEFAULTS[key])
            combo.blockSignals(False)
        self._update_stepper_buttons()
        self.update_viewing_preferences()

    def reset_all_settings(self):
        """Restore all supported preferences without touching archives."""
        self.set_theme("light")
        self.reset_viewing_preferences()

    def set_theme(self, mode, *, persist=True):
        """Apply shell colors without touching the archived HTML or selection."""
        mode = mode if mode in ("light", "dark") else "light"
        self.theme = mode
        self.ui.sidebarToggle.setIcon(
            QIcon(str(Path(__file__).with_name("ui") / "icons" / f"sidebar-{mode}.svg"))
        )
        self.setStyleSheet(stylesheet_for(self._light_stylesheet, mode))
        self._bookmark_sidebar.set_theme(mode)
        self._calendar_view.set_theme(mode)
        if self.statistics_widget is not None:
            self.statistics_widget.graph.set_theme(mode)
        close_icon = QIcon(
            str(Path(__file__).with_name("ui") / "icons" / f"close-{mode}.svg")
        )
        for button in self.findChildren(_TabCloseButton):
            button.setIcon(close_icon)
        foreground, background, border = (
            (LIGHT_GREEN, BUTTON_CHARCOAL, BUTTON_GRAY_BORDER)
            if mode == "dark"
            else (OLIVE, OFF_WHITE, WARM_GRAY_BORDER)
        )
        hover, focus = (DARK_SAGE, LIGHT_MOSS) if mode == "dark" else (PALE_SAGE, SAGE)
        self.popout.setStyleSheet(
            f"QToolButton {{ color: {foreground}; background: {background}; border: 1px solid {border}; border-radius: 8px; }}"
            f"QToolButton:hover, QToolButton:focus {{ background: {hover}; border-color: {focus}; }}"
        )
        self.ui.lightModeButton.setChecked(mode == "light")
        self.ui.darkModeButton.setChecked(mode == "dark")
        if persist:
            self.settings.setValue("appearance/theme", mode)
            self.settings.sync()

    def _focus_capture(self, visible):
        if visible:
            self.ui.urlInput.setFocus()

    def _capture_input_changed(self):
        if self._capture_request is None:
            self.ui.captureStatus.clear()
            self.ui.captureButton.setText("Save page")
            self.ui.captureButton.setEnabled(True)

    def request_capture(self):
        if (
            self.ui.urlInput.is_composing
            or self._closed
            or self._capture_request is not None
            or not self.ui.captureButton.isEnabled()
        ):
            return
        url = self.ui.urlInput.text().strip()
        if not url:
            return
        start_archive = getattr(self._service, "start_archive", None)
        if start_archive is None:
            # Keep the Designer/demo seam explicit; demo saves never pretend
            # to persist a webpage.
            self.capture_requested.emit(url)
            self.ui.captureStatus.setText("Saving is unavailable.")
            return
        options = {}
        if self.ui.crawlEnabledCheck.isChecked():
            self.ui.crawlDepthInput.interpretText()
            options["crawl"] = {
                "enable": True,
                "depth": self.ui.crawlDepthInput.value(),
                "top_level_only": self.ui.crawlSameDomainCheck.isChecked(),
            }
        try:
            self._capture = capture = start_archive(url, **options)
        except NotImplementedError:
            # Service doesn't actually support captures (demo mode)
            self.capture_requested.emit(url)
            self.ui.captureStatus.setText("Saving is unavailable.")
            return
        self.capture_requested.emit(url)

        async def operation():
            return snapshot_id(await capture.result())

        self.ui.urlInput.setEnabled(False)
        self.ui.captureOptionsPanel.setEnabled(False)
        self.ui.captureButton.setEnabled(False)
        self.capture_progress.show()
        self.ui.captureStatus.setText("Saving page…")
        self._capture_request = self._start_task(
            self._capture_operation(url, options),
            self._capture_result,
            self._capture_error,
        )

    async def _capture_operation(self, url, options):
        result = await self._capture.result()
        return snapshot_id(result)

    def cancel_capture(self):
        if self._capture is None:
            self.ui.savePageButton.setChecked(False)
            return
        if self._cancel_request is not None:
            return
        self.ui.cancelCaptureButton.setEnabled(False)
        self.ui.captureStatus.setText("Cancelling…")
        self._cancel_request = self._start_task(
            self._capture.cancel(),
            self._cancel_result,
            self._cancel_error,
        )

    def _cancel_result(self, request, accepted):
        if request == self._cancel_request and not accepted:
            self._cancel_error(request, None)

    def _cancel_error(self, request, failure):
        if request != self._cancel_request:
            return
        self._cancel_request = None
        self.ui.cancelCaptureButton.setEnabled(True)
        self.ui.captureStatus.setText(
            "Could not confirm cancellation. Save still pending."
        )

    def _finish_capture(self):
        self._capture_request = None
        self._capture = self._cancel_request = None
        self.capture_progress.hide()
        self.ui.urlInput.setEnabled(True)
        self.ui.captureOptionsPanel.setEnabled(True)
        self.ui.cancelCaptureButton.setEnabled(True)

    def _capture_result(self, request_id, value):
        if self._closed or request_id != self._capture_request:
            return
        self._finish_capture()
        self.ui.captureButton.setText("Saved")
        self.ui.captureButton.setEnabled(False)
        self.ui.captureStatus.setText("Page saved. Snapshot: " + value)
        self.search()

    def _capture_error(self, request_id, failure):
        if self._closed or request_id != self._capture_request:
            return
        self._finish_capture()
        self.ui.captureButton.setEnabled(True)
        if isinstance(failure, ArchiveCancelledError):
            self.ui.captureButton.setText("Save page")
            self.ui.captureStatus.setText(
                error_text(failure) + " URL and options kept."
            )
        else:
            self.ui.captureButton.setText("Retry")
            self.ui.captureStatus.setText(error_text(failure) + " URL kept.")
            logger.debug("Archive request failed", exc_info=failure)
        self.ui.urlInput.setFocus()

    def _invalidate_search(self):
        if self._search_request is not None:
            self._search_request.cancel()
            self._search_request = None
        self.ui.snapshotList.setEnabled(False)
        self._update_delete_button()

    def _schedule_search(self):
        if self.ui.searchInput.is_composing:
            self._debounce.stop()
            return
        self._invalidate_search()
        self.ui.archiveCount.setText("Searching…")
        self._debounce.start()

    def search(self, *_):
        if self._closed or self.ui.searchInput.is_composing:
            return
        self._debounce.stop()
        self._invalidate_search()
        self.retry_search_button.hide()
        self.statusBar().clearMessage()
        self.ui.archiveCount.setText("Searching…")
        query = self.ui.searchInput.text().strip()
        self._search_request = self._start_task(
            self._service.search_snapshots(query),
            self._search_result,
            self._search_error,
        )

    def _search_error(self, request_id, failure):
        if self._closed or request_id != self._search_request:
            return
        self._search_request = None
        self._snapshots = []
        self.ui.snapshotList.clear()
        self.ui.snapshotList.setEnabled(True)
        self.ui.archiveCount.setText("Could not load archives")
        self._update_delete_button()
        self.retry_search_button.show()
        self.statusBar().showMessage(error_text(failure))
        logger.debug("Search failed", exc_info=failure)

    def _search_result(self, request_id, snapshots):
        if self._closed or request_id != self._search_request:
            return
        self._search_request = None
        u = self.ui
        checked_ids = set(self._checked_snapshot_ids())
        self._snapshot_range_anchor = None
        self._hover_item = None
        self.popout.hide()
        u.snapshotList.blockSignals(True)
        u.snapshotList.clear()
        self._snapshots = snapshots
        for snapshot in self._snapshots:
            date = snapshot.archived_at.astimezone().strftime(
                "%b %d, %Y · %I:%M %p"
            )
            item = QListWidgetItem(
                f"{snapshot.url}\n{date}\nID: {snapshot.id}"
            )
            item.setData(Qt.ItemDataRole.UserRole, snapshot)
            if u.selectSnapshotsButton.isChecked():
                item.setCheckState(
                    Qt.CheckState.Checked
                    if snapshot.id in checked_ids
                    else Qt.CheckState.Unchecked
                )
            item.setToolTip(f"{snapshot.url}\n{date}\nID: {snapshot.id}")
            item.setSizeHint(QSize(230, 96))
            u.snapshotList.addItem(item)
        count = len(self._snapshots)
        u.archiveCount.setText(f"{count} snapshot{'s' if count != 1 else ''}")
        u.snapshotList.blockSignals(False)
        u.snapshotList.setEnabled(True)
        self._update_delete_button()
        if self._active_tab_id is not None:
            self._sync_list_selection()
        else:
            self._clear_reader()
            u.emptyMessage.setText(
                "No archive open."
                if count
                else (
                    "No matching archives."
                    if u.searchInput.text()
                    else "No archived webpages yet."
                )
            )

    def _set_snapshot_selection_mode(self, active):
        u = self.ui
        self._snapshot_range_anchor = None
        u.selectSnapshotsButton.setText("Cancel" if active else "Select")
        u.deleteSnapshotsButton.setVisible(active)
        check_state = Qt.CheckState.Unchecked if active else None
        with QSignalBlocker(u.snapshotList):
            for row in range(u.snapshotList.count()):
                u.snapshotList.item(row).setData(
                    Qt.ItemDataRole.CheckStateRole, check_state
                )
        self._update_delete_button()

    def _snapshot_check_changed(self, item):
        row = self.ui.snapshotList.row(item)
        if item.checkState() == Qt.CheckState.Checked:
            self._snapshot_range_anchor = row
        elif row == self._snapshot_range_anchor:
            self._snapshot_range_anchor = None
        self._update_delete_button()

    def _check_snapshot_range(self, item):
        u = self.ui
        snapshots = u.snapshotList
        row = snapshots.row(item)
        u.selectSnapshotsButton.setChecked(True)
        if self._snapshot_range_anchor is None:
            current = snapshots.currentItem()
            self._snapshot_range_anchor = (
                snapshots.row(current)
                if current is not None and current.isSelected()
                else row
            )
        start, end = sorted((self._snapshot_range_anchor, row))
        with QSignalBlocker(snapshots):
            snapshots.setFocus(Qt.FocusReason.MouseFocusReason)
            for index in range(start, end + 1):
                snapshots.item(index).setCheckState(Qt.CheckState.Checked)
        self._update_delete_button()

    def _checked_snapshot_ids(self):
        if not self.ui.selectSnapshotsButton.isChecked():
            return []
        snapshots = self.ui.snapshotList
        return list(
            dict.fromkeys(
                snapshots.item(row).data(Qt.ItemDataRole.UserRole).id
                for row in range(snapshots.count())
                if snapshots.item(row).checkState() == Qt.CheckState.Checked
            )
        )

    def _update_delete_button(self):
        count = len(self._checked_snapshot_ids())
        button = self.ui.deleteSnapshotsButton
        button.setEnabled(
            count > 0
            and self._delete_request is None
            and self.ui.snapshotList.isEnabled()
        )
        button.setText(
            f"Delete selected ({count})" if count else "Delete selected"
        )

    def _delete_checked_snapshots(self):
        self._confirm_snapshot_deletion(self._checked_snapshot_ids())

    def _delete_snapshots_from_shortcut(self):
        if self.ui.selectSnapshotsButton.isChecked():
            self._delete_checked_snapshots()
            return
        snapshot_ids = [
            item.data(Qt.ItemDataRole.UserRole).id
            for item in self.ui.snapshotList.selectedItems()
        ]
        self._confirm_snapshot_deletion(snapshot_ids)

    def _confirm_snapshot_deletion(self, snapshot_ids):
        if (
            not snapshot_ids
            or self._delete_request is not None
            or not self.ui.snapshotList.isEnabled()
        ):
            return
        count = len(snapshot_ids)
        noun = "snapshot" if count == 1 else "snapshots"
        dialog = QMessageBox(
            QMessageBox.Icon.Warning,
            "Delete snapshots",
            f"Permanently delete {count} {noun}?",
            QMessageBox.StandardButton.Cancel,
            self,
        )
        delete_button = dialog.addButton(
            "Delete", QMessageBox.ButtonRole.DestructiveRole
        )
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        dialog.exec()
        if dialog.clickedButton() is not delete_button:
            return

        self.statusBar().clearMessage()
        self._delete_request = self._start_task(
            self._service.delete_snapshots(snapshot_ids),
            lambda request, _: self._snapshots_deleted(snapshot_ids),
            lambda request, error: self._snapshot_delete_error(
                count, noun, error
            ),
        )
        self._update_delete_button()

    def _snapshot_delete_error(self, count, noun, error):
        self._delete_request = None
        self._update_delete_button()
        logger.error("Could not delete snapshots", exc_info=error)
        QMessageBox.critical(
            self, "Deletion failed", f"Could not delete {count} {noun}."
        )

    def _snapshots_deleted(self, snapshot_ids):
        self._delete_request = None
        count = len(snapshot_ids)
        noun = "snapshot" if count == 1 else "snapshots"
        self.ui.selectSnapshotsButton.setChecked(False)
        for snapshot_id in snapshot_ids:
            self._close_tab_id(snapshot_id)
            window = self._windows.get(snapshot_id)
            if window is not None:
                window.close()
        self.search()
        self._bookmark_sidebar.search()  # Refresh the list
        self.statusBar().showMessage(f"Deleted {count} {noun}.", 5000)

    def _select_item(self, item, _previous):
        if item is not None:
            self.open_in_tab(item.data(Qt.ItemDataRole.UserRole))
            if self.ui.snapshotList.hasFocus():
                self._position_popout(item)

    def _navigate_to_bookmark(self, bookmark):
        """Route to either snapshot or file navigation."""
        if bookmark.snapshot_id is not None:
            # Snapshot bookmark: fetch and open
            self._bookmark_nav_request = self._start_task(
                self._service.get_snapshot_by_id(bookmark.snapshot_id),
                self._bookmark_nav_result,
                self._bookmark_nav_error,
            )
        elif bookmark.file_id is not None:
            # File bookmark: resolve to parent snapshot, then navigate
            self._bookmark_nav_request = self._start_task(
                self._service.get_file_info(bookmark.file_id),
                self._file_info_result,
                self._bookmark_nav_error,
            )
        else:
            self.statusBar().showMessage("Invalid bookmark.")

    def _on_calendar_snapshot_opened(self, snapshot):
        """Handle snapshot opened from calendar view."""
        u = self.ui
        # Switch back to archives page (first tab)
        u.mainStack.setCurrentWidget(u.archivesPage)
        u.archivesButton.setChecked(True)
        # Open the snapshot
        self.open_in_tab(snapshot)

    def _file_info_result(self, request_id, file_info):
        """Got file info, now open snapshot and navigate to file."""
        if self._closed or request_id != self._bookmark_nav_request:
            return
        self._bookmark_nav_request = None

        # Fetch the snapshot to get its object
        self._bookmark_nav_request = self._start_task(
            self._service.get_snapshot_by_id(file_info.snapshot_id),
            lambda rid, snapshot: self._open_snapshot_and_file(
                rid, snapshot, file_info
            ),
            self._bookmark_nav_error,
        )

    def _open_snapshot_and_file(self, request_id, snapshot, file_info):
        """Open snapshot and navigate to specific file."""
        if self._closed or request_id != self._bookmark_nav_request:
            return
        self._bookmark_nav_request = None

        # Check if snapshot already open
        if snapshot.id in self._tabs:
            # Already open - activate tab and navigate
            self._activate_snapshot_tab(snapshot.id)
            self._navigate_viewer_to_file(snapshot.id, file_info)
        else:
            # Open snapshot with file navigation
            self.open_in_tab(snapshot, file_info=file_info)

    def _navigate_viewer_to_file(self, snapshot_id: str, file_info):
        """Load specific file content into the snapshot's viewer."""
        state = self._tabs[snapshot_id]
        self._bookmark_nav_request = self._start_task(
            self._service.load_file(file_info.id),
            lambda rid, doc: self._show_file(rid, snapshot_id, doc),
            self._bookmark_nav_error,
        )

    def _show_file(self, request_id, snapshot_id, document):
        """Display the loaded file in the viewer."""
        if self._closed or request_id != self._bookmark_nav_request:
            return
        self._bookmark_nav_request = None
        if snapshot_id not in self._tabs:
            return
        state = self._tabs[snapshot_id]
        state["document"] = document
        state["available"] = True
        state["loading"] = False
        state["viewer"].display_document(document)
        # Update the raw HTML display as well
        state["source"] = document.source
        if self._active_tab_id == snapshot_id:
            self.ui.rawHtml.setPlainText(document.source)

    def _bookmark_nav_result(self, request_id, snapshot):
        """Handle snapshot bookmark result."""
        if self._closed or request_id != self._bookmark_nav_request:
            return
        self._bookmark_nav_request = None
        self.open_in_tab(snapshot)

    def _bookmark_nav_error(self, request_id, failure):
        """Handle bookmark navigation errors."""
        if self._closed or request_id != self._bookmark_nav_request:
            return
        self._bookmark_nav_request = None
        self.statusBar().showMessage(
            "Bookmark unavailable. " + error_text(failure)
        )
        logger.debug("Bookmark navigation failed", exc_info=failure)

    def _request_new_bookmark(self):
        """Open a dialog to create a bookmark for the active archive."""
        if self._active_tab_id is None:
            self.statusBar().showMessage("No archive is open.")
            return

        state = self._tabs[self._active_tab_id]
        snapshot = state["snapshot"]
        viewer = state["viewer"]

        # Get current URL from the webview
        viewer_url = viewer.url().toString()
        page_title = self.ui.pageTitle.text() or snapshot.url

        dialog = NewBookmarkDialog(
            snapshot_id=snapshot.id,
            snapshot_url=snapshot.url,
            viewer_url=viewer_url,
            page_title=page_title,
            parent=self,
        )

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        name = dialog.get_name()
        if not name:
            self.statusBar().showMessage("Bookmark name cannot be empty.")
            return

        target_type = dialog.get_target_type()
        target_id = dialog.get_target_id()

        if target_type == BookmarkTargetType.SNAPSHOT:
            # Create snapshot bookmark directly via the widget
            self._bookmark_sidebar.create_bookmark(
                name, snapshot_id=snapshot.id
            )
        else:
            # Create file bookmark - need to find the file ID
            self._bookmark_create_request = self._start_task(
                self._find_and_create_file_bookmark(
                    name, snapshot.id, target_id
                ),
                self._bookmark_create_result,
                self._bookmark_create_error,
            )

    async def _find_and_create_file_bookmark(
        self, name: str, snapshot_id: str, url: str
    ) -> str:
        """Find the file matching the URL and create the bookmark."""
        files = await self._service.list_files(snapshot_id)

        # Strip fragment from URL for matching (fragments are client-side only)
        url_parts = urlsplit(url)
        url = url_parts._replace(fragment="").geturl()

        # Match URL to file (accounting for base_url prefix)
        base_url = self._service.base_url

        # Try to match with and without base_url prefix
        target_paths = []
        if url.startswith(base_url):
            target_paths.append(url[len(base_url) :])
        target_paths.append(url)

        matching_files = []
        for file_info in files:
            file_url = file_info.url
            if (
                file_url in target_paths
                or (base_url + file_url) in target_paths
                or file_url == url
            ):
                matching_files.append(file_info)

        if not matching_files:
            raise ValueError("Current page not found in snapshot.")

        return await self._service.create_bookmark(
            name, file_id=matching_files[0].id
        )

    def _bookmark_create_result(self, request_id, bookmark_id):
        """Handle successful bookmark creation."""
        if self._closed or request_id != self._bookmark_create_request:
            return
        self._bookmark_create_request = None
        self.statusBar().showMessage(f"Bookmark created: {bookmark_id}")
        self._bookmark_sidebar.search()  # Refresh the list

    def _bookmark_create_error(self, request_id, failure):
        """Handle bookmark creation errors."""
        if self._closed or request_id != self._bookmark_create_request:
            return
        self._bookmark_create_request = None
        self.statusBar().showMessage(error_text(failure))
        logger.debug("Bookmark creation failed", exc_info=failure)

    def _rename_bookmark_dialog(self, bookmark):
        """Open a dialog to rename the bookmark."""
        dialog = RenameBookmarkDialog(bookmark, parent=self)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        new_name = dialog.get_new_name()
        if not new_name:
            self.statusBar().showMessage("Bookmark name cannot be empty.")
            return

        # Delegate to bookmark sidebar widget
        self._bookmark_sidebar.rename_bookmark(bookmark.id, new_name)

    def _delete_bookmark_dialog(self, bookmark):
        """Show confirmation dialog for deleting a bookmark."""
        from PySide6.QtWidgets import QMessageBox

        reply = QMessageBox.question(
            self,
            "Delete Bookmark",
            f'Are you sure you want to delete "{bookmark.name}"?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._bookmark_sidebar.delete_bookmark(bookmark.id)

    def _activate_snapshot_tab(self, snapshot_id):
        """Switch to the tab containing this snapshot."""
        for index in range(self.tab_bar.count()):
            if self.tab_bar.tabData(index) == snapshot_id:
                self.tab_bar.setCurrentIndex(index)
                return

    def open_in_tab(self, snapshot, file_info: Optional[FileInfo] = None):
        for index in range(self.tab_bar.count()):
            if self.tab_bar.tabData(index) == snapshot.id:
                self.tab_bar.setCurrentIndex(index)
                return
        viewer = ArchiveViewer(self._browser_pages)
        viewer.apply_viewing_preferences(self.viewing_preferences)
        viewer.setHtml("")
        self._browser_pages.addWidget(viewer)
        self._tabs[snapshot.id] = {
            "snapshot": snapshot,
            "viewer": viewer,
            "source": "",
            "available": False,
            "loading": True,
            "document": None,
            "raw": False,
            "raw_scroll": 0,
            "pending_file_info": file_info,
        }
        request_id = self._start_task(
            self._service.load_archive(snapshot),
            self._document_result,
            self._document_error,
        )
        self._document_requests[request_id] = snapshot.id
        parts = urlsplit(snapshot.url)
        title = (
            parts.path.rstrip("/").rsplit("/", 1)[-1]
            or parts.hostname
            or snapshot.url
        )
        self.tab_bar.blockSignals(True)
        index = self.tab_bar.addTab(title)
        self.tab_bar.setTabData(index, snapshot.id)
        close_host = QWidget(self.tab_bar)
        close_host.setObjectName("tabCloseHost")
        close_host.setFixedSize(30, 22)
        close_button = _TabCloseButton(close_host)
        close_button.move(4, 0)
        close_button.setAccessibleName(f"Close {snapshot.url}")
        close_button.setIcon(
            QIcon(
                str(
                    Path(__file__).with_name("ui")
                    / "icons"
                    / f"close-{self.theme}.svg"
                )
            )
        )
        close_button.clicked.connect(
            lambda _checked=False, key=snapshot.id: self._close_tab_id(key)
        )
        self.tab_bar.setTabButton(
            index, QTabBar.ButtonPosition.LeftSide, close_host
        )
        self.tab_bar.setTabToolTip(
            index,
            snapshot.url
            + "\n"
            + snapshot.archived_at.astimezone().strftime(
                "%b %d, %Y · %I:%M %p"
            ),
        )
        self.tab_bar.blockSignals(False)
        self.tab_bar.setCurrentIndex(index)
        self._activate_tab(index)
        self.snapshot_requested.emit(snapshot)

    def _document_result(self, request_id, document):
        key = self._document_requests.pop(request_id, None)
        if self._closed or key not in self._tabs:
            return
        state = self._tabs[key]
        state.update(
            source=document.source,
            document=document,
            available=True,
            loading=False,
        )
        state["viewer"].display_document(document)
        if key == self._active_tab_id:
            self._active_tab_id = None
            self._activate_tab(self.tab_bar.currentIndex())
        if state.pop("popout", False):
            self.open_in_window(state["snapshot"])

        # If there's a pending file navigation, execute it now
        if file_info := state.pop("pending_file_info", None):
            self._navigate_viewer_to_file(key, file_info)

    def _document_error(self, request_id, failure):
        key = self._document_requests.pop(request_id, None)
        if self._closed or key not in self._tabs:
            return
        self._tabs[key]["loading"] = False
        if key == self._active_tab_id:
            self.ui.emptyMessage.setText("Archived file is unavailable.")
            self.statusBar().showMessage(error_text(failure))
        logger.debug("Open archive failed", exc_info=failure)

    def _save_tab_state(self):
        state = self._tabs.get(self._active_tab_id)
        if state is not None:
            state["raw"] = self.ui.rawButton.isChecked()
            state["raw_scroll"] = self.ui.rawHtml.verticalScrollBar().value()

    def _activate_tab(self, index):
        if index < 0:
            self._clear_reader()
            return
        key = self.tab_bar.tabData(index)
        state = self._tabs.get(key)
        if state is None:
            return
        if key == self._active_tab_id:
            return
        self._save_tab_state()
        self._active_tab_id = key
        self._snapshot = state["snapshot"]
        self.viewer = state["viewer"]
        self._browser_pages.setCurrentWidget(self.viewer)
        self.ui.pageTitle.setText(self.tab_bar.tabText(index))
        self.ui.currentUrl.setText(self._snapshot.url)
        self.ui.snapshotDate.setText(
            "Saved "
            + self._snapshot.archived_at.astimezone().strftime(
                "%b %d, %Y · %I:%M %p"
            )
        )
        self.ui.rawHtml.setPlainText(state["source"])
        self.ui.rawHtml.verticalScrollBar().setValue(state["raw_scroll"])
        self.ui.rawButton.setChecked(state["raw"])
        self.ui.pageButton.setChecked(not state["raw"])
        self.ui.openWindowButton.setEnabled(state["available"])
        if state["available"]:
            self._show_content()
        else:
            self.ui.emptyMessage.setText(
                "Loading archive…"
                if state.get("loading")
                else "Archived file is unavailable."
            )
            self.ui.viewerStack.setCurrentWidget(self.ui.emptyPage)
        self._sync_list_selection()
        self.statusBar().clearMessage()

    def _sync_list_selection(self):
        self.ui.snapshotList.blockSignals(True)
        selected = -1
        for row, snapshot in enumerate(self._snapshots):
            if snapshot.id == self._active_tab_id:
                selected = row
                break
        self.ui.snapshotList.setCurrentRow(selected)
        self.ui.snapshotList.blockSignals(False)

    def _clear_reader(self):
        self._active_tab_id = None
        self._snapshot = None
        self.viewer = self._idle_viewer
        self.ui.openWindowButton.setEnabled(False)
        self.ui.pageTitle.setText("Archive")
        self.ui.currentUrl.clear()
        self.ui.snapshotDate.clear()
        self.ui.rawHtml.clear()
        self.ui.emptyMessage.setText("No archive open.")
        self.ui.viewerStack.setCurrentWidget(self.ui.emptyPage)
        self.ui.snapshotList.blockSignals(True)
        self.ui.snapshotList.setCurrentRow(-1)
        self.ui.snapshotList.blockSignals(False)

    def _close_tab_id(self, key):
        for index in range(self.tab_bar.count()):
            if self.tab_bar.tabData(index) == key:
                self.close_tab(index)
                break

    def close_tab(self, index):
        if not 0 <= index < self.tab_bar.count():
            return
        key = self.tab_bar.tabData(index)
        state = self._tabs.pop(key)
        for request_id, tab_id in tuple(self._document_requests.items()):
            if tab_id == key:
                request_id.cancel()
                self._document_requests.pop(request_id)
        self.tab_bar.removeTab(index)
        self._browser_pages.removeWidget(state["viewer"])
        state["viewer"].deleteLater()
        if not self._tabs:
            self._clear_reader()
        else:
            self._activate_tab(self.tab_bar.currentIndex())

    def _show_content(self):
        if self._active_tab_id in self._tabs:
            self._tabs[self._active_tab_id][
                "raw"
            ] = self.ui.rawButton.isChecked()
        if self.ui.openWindowButton.isEnabled():
            self.ui.viewerStack.setCurrentWidget(
                self.ui.rawPage
                if self.ui.rawButton.isChecked()
                else self.ui.webPage
            )

    def _position_popout(self, item):
        self._hover_item = item
        rect = self.ui.snapshotList.visualItemRect(item)
        if rect.isValid():
            self.popout.move(
                self.ui.snapshotList.viewport().width() - 36, rect.top() + 12
            )
            self.popout.show()
            self.popout.raise_()

    def _popout_hovered(self):
        if self._hover_item is not None:
            self.open_in_window(
                self._hover_item.data(Qt.ItemDataRole.UserRole)
            )

    def eventFilter(self, obj, event):
        u = self.ui
        if obj is u.statisticsScrollArea and event.type() == QEvent.Type.Resize:
            margins = u.statisticsContents.layout().contentsMargins()
            available_width = (
                event.size().width()
                - u.statisticsScrollArea.verticalScrollBar().sizeHint().width()
                - margins.left()
                - margins.right()
            )
            if self.statistics_widget.reflow(available_width):
                layout = u.statisticsContents.layout()
                layout.invalidate()
                layout.activate()
                # Recalculate the scroll range after the content lays out again.
                QApplication.postEvent(obj, QEvent(QEvent.Type.LayoutRequest))
        snapshots = self.ui.snapshotList
        if obj is snapshots.viewport():
            if event.type() in (
                QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseButtonDblClick,
            ):
                self._shift_clicked_snapshot = False
                if (
                    event.button() == Qt.MouseButton.LeftButton
                    and event.modifiers() == Qt.KeyboardModifier.ShiftModifier
                ):
                    item = snapshots.itemAt(event.position().toPoint())
                    if item is not None:
                        self._shift_clicked_snapshot = True
                        self._check_snapshot_range(item)
                        return True
            if (
                event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
                and self._shift_clicked_snapshot
            ):
                self._shift_clicked_snapshot = False
                return True
            if event.type() == QEvent.Type.Leave:
                if not self.popout.underMouse() and not self.popout.hasFocus():
                    self.popout.hide()
        if obj is snapshots and event.type() == QEvent.Type.FocusIn:
            item = snapshots.currentItem()
            if item:
                self._position_popout(item)
        return super().eventFilter(obj, event)

    def open_in_window(self, snapshot):
        if snapshot is None:
            return
        state = self._tabs.get(snapshot.id)
        if state is None:
            self.open_in_tab(snapshot)
            self._tabs[snapshot.id]["popout"] = True
            return
        if state.get("loading"):
            state["popout"] = True
            return
        document = state.get("document")
        if document is None:
            self.statusBar().showMessage("Archived file is unavailable.")
            return
        if snapshot.id in self._windows:
            window = self._windows[snapshot.id]
            window.showNormal()
            window.raise_()
            window.activateWindow()
            return
        window = QMainWindow(self)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.setWindowTitle(f"Webber — {snapshot.url}")
        window.resize(1000, 720)
        viewer = ArchiveViewer(window)
        viewer.apply_viewing_preferences(self.viewing_preferences)
        viewer.display_document(document)
        window.setCentralWidget(viewer)
        self._windows[snapshot.id] = window
        window.destroyed.connect(
            lambda _obj=None, key=snapshot.id: self._windows.pop(key, None)
        )
        window.show()

    def closeEvent(self, event):
        self._closed = True
        self._debounce.stop()
        for task in tuple(self._tasks):
            task.cancel()
        self._document_requests.clear()
        if self._bookmark_create_request is not None:
            self._bookmark_create_request.cancel()
        if self._bookmark_nav_request is not None:
            self._bookmark_nav_request.cancel()
        self._bookmark_sidebar.cancel_all_tasks()
        close_service = getattr(self._service, "close", None)
        if close_service is not None:
            close_service()
        if self.statistics_widget is not None:
            self.statistics_widget._handle_cancel()
        for window in list(self._windows.values()):
            window.close()
        super().closeEvent(event)

    def export_button_control(self, enabled: bool):
        self.exportButton.setEnabled(enabled)
        self.exportSnapButton.setEnabled(enabled)

    def current_snapshot(self) -> str | None:
        state = self._tabs.get(self._active_tab_id)

        if state is None or not state["available"]:
            return None

        snapshot = state["snapshot"]

        if not snapshot:
            return None

        return snapshot.id

    def open_file_browser_dialog(self, option: str):
        if not option:
            QMessageBox.critical(
                self,
                "Unable to Export!",
                "You cannot export a specific snapshot with no snapshot in view!",
            )
            return

        directory = QFileDialog.getExistingDirectory(
            self, "Select a Directory to export to", ""
        )
        if directory:
            self.export_button_control(False)
            self._perform_export_task(directory, option)

    def _perform_export_task(self, destination: str, option: str):
        task = asyncio.create_task(
            self._service.export_archive(option, destination)
        )
        task.add_done_callback(self._on_export_finish)

    def _on_export_finish(self, task):
        name = None
        try:
            if task.cancelled():
                return
            if task.exception() is not None:
                QMessageBox.critical(
                    self,
                    "Export task failed!",
                    "An error occured exporting the archive.",
                )
            else:
                final_name = task.result()
                QMessageBox.information(
                    self,
                    "Export Complete",
                    f"Archive exported to {final_name}",
                )
        finally:
            self.export_button_control(True)
