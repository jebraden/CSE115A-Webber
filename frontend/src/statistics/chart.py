"""
Line chart for the Webber statistics panel.
"""

import math

import matplotlib

matplotlib.use("svg")
import matplotlib.pyplot as plt
from PySide6.QtCore import Qt
from PySide6.QtGui import QWheelEvent, QKeyEvent
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtSvg import QSvgRenderer
from typing import override, Any, NamedTuple
from ..themes import (
    OFF_WHITE,
    NEAR_BLACK,
    CHARCOAL,
    PALE_GRAY,
    WARM_GRAY_BORDER,
    DARK_GRAY_BORDER,
    OLIVE,
    LIGHT_GREEN,
)
from collections.abc import Iterable
from io import BytesIO


class PlotData(NamedTuple):
    label: str
    x_data: list[Any]
    y_data: list[Any]
    color: str


ZOOM_FACTOR = 1.1
MIN_ZOOM = 0.01
MAX_ZOOM = 1000.0


class LineChart(QGraphicsView):
    """A line chart implementation, based on matplotlib and Qt."""

    def __init__(self, *args: Any, **kwargs: Any):
        """Construct the LineChart."""
        super().__init__(*args, **kwargs)

        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)

        self.setScene(QGraphicsScene())
        self._render: QSvgRenderer | None = None
        self._item: QGraphicsSvgItem | None = None

        self.x_label: str = ""
        self.y_label: str = ""
        self._plot_data: list[PlotData] = []
        self._theme = "light"
        self._zoom_factor = 1.0

    def set_theme(self, mode: str):
        self._theme = mode
        if self._item is not None:
            self.update_graph()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Scrollbars can resize the viewport during a wheel zoom.
        if self._zoom_factor == 1.0:
            self._fit_graph()

    def _fit_graph(self):
        if self._item is not None:
            self.fitInView(self._item, Qt.AspectRatioMode.KeepAspectRatio)

    def clear_data(self):
        """Clear this plots data.

        Make sure to call `update_graph` to actually redraw the data.
        """
        self._plot_data = []

    def add_data(self, label: str, x_data: list[Any], y_data: list[Any], color: str):
        """Add a new axis to the plot.

        Make sure to call `update_graph` to actually redraw the data.

        Arguments:
        x_data -- the plots x data
        y_data -- the plots y data
        color -- the color of the new line
        """
        self._plot_data.append(PlotData(label, x_data, y_data, color))

    def update_graph(self):
        """Repaint the graph.

        This regenerates the actual graph image.
        """
        dark = self._theme == "dark"
        background = NEAR_BLACK if dark else OFF_WHITE
        foreground = PALE_GRAY if dark else CHARCOAL
        border = DARK_GRAY_BORDER if dark else WARM_GRAY_BORDER
        accent = LIGHT_GREEN if dark else OLIVE
        fig, ax = plt.subplots(layout="constrained")
        fig.patch.set_facecolor(background)
        ax.set_facecolor(background)
        ax.tick_params(colors=foreground)
        ax.xaxis.label.set_color(foreground)
        ax.yaxis.label.set_color(foreground)
        for spine in ax.spines.values():
            spine.set_color(border)
        try:
            ax.set_title("")
            ax.set_xlabel(self.x_label)
            ax.set_ylabel(self.y_label)
            for label, x_data, y_data, color in self._plot_data:
                ax.plot(x_data, y_data, color=accent, label=label)
            # if self._plot_data:
            #     ax.legend()

            with BytesIO() as io:
                fig.savefig(io, format="svg")
                io.seek(0)
                self._render = QSvgRenderer(io.getvalue())
        finally:
            plt.close(fig)

        self.resetTransform()
        if self._item:
            self.scene().removeItem(self._item)
        self._item = QGraphicsSvgItem()
        self._item.setSharedRenderer(self._render)
        self.scene().addItem(self._item)
        self.scene().setSceneRect(self._item.boundingRect())
        self._zoom_factor = 1.0
        self._fit_graph()

    @override
    def keyPressEvent(self, event: QKeyEvent):
        """Handle key press event."""
        if event.text() == "0":
            self._zoom_factor = 1.0
            self._fit_graph()
            event.accept()
        else:
            super().keyPressEvent(event)

    @property
    def zoom(self) -> float:
        return self.transform().m11()

    @override
    def wheelEvent(self, event: QWheelEvent):
        """Handle mouse scroll events."""
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if not delta:
            event.ignore()
            return

        factor = ZOOM_FACTOR if delta > 0 else 1 / ZOOM_FACTOR
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, self._zoom_factor * factor))
        if math.isclose(zoom, 1.0):
            self._zoom_factor = 1.0
            self._fit_graph()
        else:
            scale = zoom / self._zoom_factor
            self._zoom_factor = zoom
            self.scale(scale, scale)
        event.accept()
