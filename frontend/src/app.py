"""Compose the central UI, shared API and owned backend on QtAsyncio."""

import argparse
import sys
import asyncio
import socket

from PySide6.QtWidgets import QApplication
import PySide6.QtAsyncio as QtAsyncio

from . import __version__
from .archive_service import (
    ArchiveService,
    MockArchiveService,
    UI_DEMO_SNAPSHOTS,
    DEMO_BOOKMARKS,
)
from .api import WebberAPI
from .backend import WebberBackend, Ready, BackendUnavailable
from .main_window import MainWindow


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--"]:
        args.pop(0)
    parser = argparse.ArgumentParser(
        description="Webber local webpage archive"
    )
    parser.add_argument(
        "--demo", action="store_true", help="show bundled sample archives"
    )
    parser.add_argument("--backend-url", help="connect to an existing backend")
    options = parser.parse_args(args)
    if options.demo and options.backend_url:
        parser.error("--demo and --backend-url cannot be combined")

    app = QApplication([sys.argv[0]])
    app.setApplicationName("Webber")
    app.setApplicationVersion(__version__)

    window = None
    backend = None

    async def start():
        nonlocal window, backend
        if options.demo:
            window = MainWindow(
                MockArchiveService(
                    UI_DEMO_SNAPSHOTS,
                    DEMO_BOOKMARKS,
                ),  # type: ignore[arg-type]
                demo=True,
            )
        elif options.backend_url:
            base_url = options.backend_url
            service = ArchiveService(base_url)
            window = MainWindow(
                service, create_snapshot=service.create_snapshot
            )
        else:
            backend = WebberBackend(auto_restart=False)
            match await backend.astart():
                case Ready(_):
                    service = ArchiveService(backend.base_url)
                    create = service.create_snapshot
                    window = MainWindow(
                        service, create_snapshot=create, demo=options.demo
                    )
                case BackendUnavailable():
                    raise RuntimeError("Backend unavailable")
        window.show()

    try:
        QtAsyncio.run(start(), handle_sigint=True)
    finally:
        if window is not None:
            window.close()
        if backend is not None:
            asyncio.run(backend.aclose())
    return 0
