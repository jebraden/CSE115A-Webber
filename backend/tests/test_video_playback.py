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
from src.scraping.video import convert_mp4_to_webm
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

    replay = urlsplit(urljoin("http://localhost/data/snap/" + html_url, source["src"]))
    db.commit()
    with Flask(__name__).test_request_context(query_string=replay.query):
        with RequestManager(db_path) as manager:
            response, status = manager.get_file_by_url(
                "snap", replay.path.removeprefix("/data/snap/"), request
            )
    assert status == 200
    if conversion_succeeds:
        local_video = html_path.parent / urlsplit(source["src"]).path
        assert local_video.read_bytes() == response["body"] == b"playback WebM"
        assert urlsplit(source["src"]).fragment == "t=1"
        assert source["type"] == response["content_type"] == "video/webm"
    else:
        assert source["type"] == response["content_type"] == "video/mp4"
        assert response["body"] == b"original MP4"
        assert "Could not create WebM playback copy" in caplog.text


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
