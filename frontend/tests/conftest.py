import asyncio
import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtAsyncio import QAsyncioEventLoop
from .async_support import run


@pytest.fixture(autouse=True)
def gui_asyncio_loop(request):
    if request.module.__name__.rsplit(".", 1)[-1] not in {
        "test_main_window",
        "test_snapshot_deletion",
        "test_fonts",
        "test_central_integration",
        "test_bookmark_sidebar",
        "test_bookmark_navigation",
        "test_bookmark_dialogs",
    } or request.node.get_closest_marker("asyncio") is not None:
        yield
        return
    app = QApplication.instance() or QApplication([])
    quit_on_close = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    loop = QAsyncioEventLoop(app, quit_qapp=False)
    asyncio.set_event_loop(loop)
    try:
        yield
    finally:

        async def clean_up():
            tasks = [
                task
                for task in asyncio.all_tasks(loop)
                if task is not asyncio.current_task()
            ]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await loop.shutdown_default_executor()

        run(app, clean_up())
        loop.close()
        app.setQuitOnLastWindowClosed(quit_on_close)
