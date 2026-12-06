"""Create offline playback copies of captured MP4 files."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory


VIDEO_PLAYBACK_HOST = "webber-playback.invalid"


async def convert_mp4_to_webm(source: Path, destination: Path) -> None:
    """Create a WebM copy with VP8 video and Opus audio, if audio is present.

    WebM is the container. VP8 is the video codec, and Opus is the audio codec.
    Publish the copy only after FFmpeg has finished successfully.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        output = Path(directory) / "video.webm"
        process = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-v", "error",
            "-protocol_whitelist", "file", "-f", "mov", "-i", str(source),
            "-map", "0:V:0", "-map", "0:a:0?",
            "-c:v", "libvpx", "-pix_fmt", "yuv420p", "-deadline", "realtime",
            "-c:a", "libopus", str(output),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, errors = await asyncio.wait_for(process.communicate(), timeout=120)
        except (TimeoutError, asyncio.CancelledError):
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.communicate()
            raise
        if process.returncode:
            raise ValueError(errors.decode(errors="replace").strip() or "FFmpeg failed")
        if output.stat().st_size == 0:
            raise ValueError("FFmpeg produced an empty WebM file")
        output.replace(destination)
