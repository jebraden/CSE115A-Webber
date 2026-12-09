"""Exercise local HTML video in the real Qt WebEngine archive viewer."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic

import pytest


# Four seconds of silent VP8 video generated from two solid-color frames.
VIDEO_FIXTURE = Path(__file__).with_name("fixtures") / "archive-video.webm"


@pytest.mark.parametrize("has_video", [True, False], ids=["play-pause", "missing-file"])
def test_local_archive_video(tmp_path, has_video):
    archive = tmp_path / "index.html"
    archive.write_text(
        """<!doctype html>
<title>Offline video archive</title>
<video controls muted preload="auto" src="media/clip.webm"></video>
<button onclick="this.textContent = 'Opened'">Open details</button>
""",
        encoding="utf-8",
    )
    if has_video:
        media = tmp_path / "media"
        media.mkdir()
        shutil.copyfile(VIDEO_FIXTURE, media / "clip.webm")

    # Match the existing WebEngine smoke test: a native crash fails just this case.
    env = {**os.environ, "PYTHONFAULTHANDLER": "1"}
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "frontend.tests.test_archive_viewer_video",
            str(archive),
            "present" if has_video else "missing",
        ],
        cwd=Path(__file__).resolve().parents[2],
        env=env,
        capture_output=True,
        text=True,
        timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def check_video(archive, has_video):
    from PySide6.QtCore import QEventLoop, QUrl
    from PySide6.QtTest import QTest
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
    from PySide6.QtWidgets import QApplication

    from frontend.src.archive_viewer import ArchiveViewer

    class LocalRequestsOnly(QWebEngineUrlRequestInterceptor):
        def __init__(self, parent):
            super().__init__(parent)
            self.blocked_urls = []

        def interceptRequest(self, request):
            url = request.requestUrl()
            if url.scheme() not in ("file", "data", "blob", "about"):
                self.blocked_urls.append(url.toString())
                request.block(True)

    app = QApplication([])
    viewer = ArchiveViewer()
    interceptor = LocalRequestsOnly(viewer)
    profile = viewer.page().profile()
    profile.setUrlRequestInterceptor(interceptor)
    viewer.resize(640, 480)
    viewer.show()

    def evaluate(script):
        loop = QEventLoop()
        results = []

        def receive(value):
            results.append(value)
            loop.quit()

        viewer.page().runJavaScript(script, receive)
        if not results:
            loop.exec()
        return results[0]

    def wait_for(predicate, message):
        deadline = monotonic() + 5
        while not predicate():
            assert monotonic() < deadline, message
            QTest.qWait(25)

    loads = []
    viewer.loadFinished.connect(loads.append)
    try:
        viewer.open_archive(str(archive))
        wait_for(lambda: loads, "Archived page did not finish loading")
        assert loads[-1], "Archived page failed to load"
        assert evaluate("document.title") == "Offline video archive"
        evaluate("window.clip = document.querySelector('video'); void 0")
        assert evaluate("window.clip.controls")

        if has_video:
            wait_for(
                lambda: evaluate("window.clip.readyState >= 2 || Boolean(window.clip.error)"),
                "Local video did not load",
            )
            assert not evaluate("Boolean(window.clip.error)"), evaluate("window.clip.error?.message")
            clip_path = archive.parent / "media" / "clip.webm"
            assert QUrl(evaluate("window.clip.currentSrc")).toLocalFile() == str(clip_path)
            assert evaluate("window.clip.videoWidth") > 0

            start_time = evaluate("window.clip.currentTime")
            evaluate("window.clip.play().catch(error => { window.playError = error.message; }); void 0")
            wait_for(
                lambda: evaluate(
                    f"window.clip.currentTime > {start_time + 0.1} || Boolean(window.playError)"
                ),
                "Playback time did not advance",
            )
            assert not evaluate("Boolean(window.playError)"), evaluate("window.playError")
            assert evaluate("!window.clip.paused")

            evaluate("window.clip.pause()")
            assert evaluate("window.clip.paused && !window.clip.ended")
            paused_at = evaluate("window.clip.currentTime")
            QTest.qWait(250)
            assert evaluate("window.clip.paused")
            assert evaluate("window.clip.currentTime") == paused_at
        else:
            wait_for(
                lambda: evaluate("Boolean(window.clip.error)"),
                "Missing video did not report a media error",
            )
            assert evaluate("window.clip.paused && window.clip.currentTime === 0")
            evaluate("document.querySelector('button').click()")
            assert evaluate("document.querySelector('button').textContent") == "Opened"

        assert not interceptor.blocked_urls, interceptor.blocked_urls
    finally:
        profile.setUrlRequestInterceptor(None)
        viewer.close()
        app.processEvents()


if __name__ == "__main__":
    check_video(Path(sys.argv[1]).resolve(), sys.argv[2] == "present")
