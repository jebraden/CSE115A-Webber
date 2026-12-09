"""Verify capture-time video conversion and offline archive references."""

from pathlib import Path
import shutil
from urllib.parse import urljoin, urlsplit
from unittest.mock import AsyncMock

from bs4 import BeautifulSoup
from flask import Flask, request
import pytest

from src.request_manager import RequestManager
from src.scraping import scraper as scraper_module
from src.scraping.video import VIDEO_PLAYBACK_HOST, convert_mp4_to_webm
from src.urlreplace import relativize_html
from tests.test_3_4_1_video_capture import capture, db_path, record_response


@pytest.mark.asyncio
@pytest.mark.parametrize("conversion_succeeds", [True, False])
async def test_archive_video_playback_copy(
    capture, db_path, monkeypatch, caplog, conversion_succeeds
):
    scraper, db, _ = capture
    html_url = "http://example.org/gallery/index.html"
    video_url = "https://cdn.example.org/clip?id=42"
    webm_url = "http://example.org/gallery/direct.webm"
    scraper.set_origin_url(html_url)
    record_response(scraper, video_url, "video/mp4", b"original MP4")
    record_response(scraper, webm_url, "video/webm", b"original WebM")
    record_response(
        scraper, html_url, "text/html",
        b'<main><video controls><source src="https://cdn.example.org/clip?id=42#t=1" '
        b'type="video/mp4"></video><video src="direct.webm"></video></main>',
    )
    await scraper._drain_tasks()

    async def convert(source, destination):
        assert source.read_bytes() == b"original MP4"
        if not conversion_succeeds:
            raise FileNotFoundError("ffmpeg")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"playback WebM")

    converter = AsyncMock(side_effect=convert)
    monkeypatch.setattr(scraper_module, "convert_mp4_to_webm", converter)
    await scraper.prepare_video_playback()
    scraper.rewrite_resource_paths()

    converter.assert_awaited_once()
    html_path = Path(scraper.saved_resources[html_url]["path"])
    source = BeautifulSoup(html_path.read_text(), "html.parser").source
    assert (html_path.parent / "direct.webm").read_bytes() == b"original WebM"
    assert Path(scraper.saved_resources[video_url]["path"]).read_bytes() == b"original MP4"

    capture_rows = db.execute("SELECT id, host FROM files").fetchall()
    assert len(capture_rows) == 3
    assert all(host != VIDEO_PLAYBACK_HOST for _, host in capture_rows)
    original_id = next(file_id for file_id, host in capture_rows if host == "cdn.example.org")
    copies = db.execute("SELECT file_id, on_disk_path FROM video_playback_copies").fetchall()

    replay_base = "http://localhost/data/snap/http/example.org/gallery/index.html"
    replay = urlsplit(urljoin(replay_base, source["src"]))
    replay_path = replay.path.removeprefix("/data/snap/")
    db.commit()
    with Flask(__name__).test_request_context(query_string=replay.query):
        with RequestManager(db_path) as manager:
            response, status = manager.get_file_by_url("snap", replay_path, request)
            assert manager.get_file_by_url("other", replay_path, request)[1] == 404
            original, original_status = manager.get_file(original_id)
            assert original_status == 200
            assert original["body"] == b"original MP4"
    assert status == 200
    if conversion_succeeds:
        local_video = (html_path.parent / urlsplit(source["src"]).path).resolve()
        assert copies == [(original_id, str(local_video))]
        assert replay.path.endswith(f"/{VIDEO_PLAYBACK_HOST}/{original_id}.webm")
        assert local_video.read_bytes() == response["body"] == b"playback WebM"
        assert urlsplit(source["src"]).fragment == "t=1"
        assert source["type"] == response["content_type"] == "video/webm"
        with db:
            db.execute("DELETE FROM files WHERE id = ?", (original_id,))
        assert not db.execute("SELECT file_id FROM video_playback_copies").fetchall()
    else:
        assert not copies
        assert source["type"] == response["content_type"] == "video/mp4"
        assert response["body"] == b"original MP4"
        assert "Could not create WebM playback copy" in caplog.text


def test_video_source_rule_resolves_base_and_ignores_picture_sources():
    markup = """
        <base href="https://cdn.example.org/media/">
        <video src="clip.mp4#t=2"></video>
        <video><source src="clip.mp4" type="video/mp4"></video>
        <picture><source src="clip.mp4" type="image/webp"></picture>
        <video src="original.webm"></video>
    """
    html = relativize_html(
        markup,
        "https://example.org/index.html",
        video_sources={
            "https://cdn.example.org/media/clip.mp4": f"https://{VIDEO_PLAYBACK_HOST}/copy.webm"
        },
    )
    soup = BeautifulSoup(html, "html.parser")
    assert soup.select_one("video[src]")["src"].endswith("/copy.webm#t=2")
    assert soup.select_one("video > source")["src"].endswith("/copy.webm")
    assert soup.select_one("video > source")["type"] == "video/webm"
    assert soup.select_one("picture > source")["src"] == "clip.mp4"
    assert soup.select_one("picture > source")["type"] == "image/webp"
    assert soup.select("video")[-1]["src"] == "original.webm"


@pytest.mark.asyncio
async def test_ffmpeg_converts_sample_mp4(tmp_path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg is required for the real conversion test")
    source = Path(__file__).resolve().parents[2] / "demo/samples/video-sample.mp4"
    original = source.read_bytes()
    destination = tmp_path / "playback.webm"

    await convert_mp4_to_webm(source, destination)

    assert destination.read_bytes().startswith(b"\x1a\x45\xdf\xa3")
    assert source.read_bytes() == original
