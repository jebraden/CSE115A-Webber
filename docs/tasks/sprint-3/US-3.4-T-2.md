---
id: US-3.4-T-2
story: US-3.4
sprint: 3
assignee: Samin Salman
estimate_hours: 6
---

# Play archived videos offline using WebM

## Description

Serves user story 3.4 by enabling offline video playback in Webber's archive
viewer. Use the complete video saved by Task 3.4.1 to create a WebM playback
copy when the input is an H.264 MP4. Preserve the original archived file.

## Why the scope changed

The original spec called for verifying playback with a format supported by the
installed Qt WebEngine build. In manual testing, the H.264 MP4 and MOV samples
failed to play. WebEngine reported `DEMUXER_ERROR_NO_SUPPORTED_STREAMS`, and
its `canPlayType()` check returned an empty string for H.264 High Profile in
MP4. We expanded this task to make archived H.264 MP4s playable by generating
a WebM copy. Task 3.4.1 specifically handles complete capture of MP4 and WebM,
so those two formats define this task's required coverage.

## Specs

- After Task 3.4.1 saves a complete H.264 MP4, use FFmpeg to generate a VP8 WebM playback copy. If the source has audio, encode its audio track as Opus.
- Track the generated WebM separately from the original capture record and serve it through the existing offline replay endpoint.
- Resolve the archived page's video reference to the local WebM copy only after conversion succeeds. A saved WebM is used directly.
- Open a saved snapshot through Webber's archive viewer and play the archived video offline using the HTML video controls.
- If FFmpeg is unavailable or conversion fails, log a warning that a playback copy could not be created. Keep the original file and video reference, and discard any incomplete output. The surrounding archived page remains usable.
- Automated tests cover conversion from a small H.264 MP4 and exercise playback with the real Qt WebEngine viewer using local fixtures.

## Requirements

- Keep the original media file byte-for-byte. Complete any conversion and
  reference updates before playback.
- Offline playback and playback tests require no internet access. FFmpeg must be on the backend's `PATH` for conversion. On macOS with Homebrew, `make setup` installs FFmpeg if it is missing. On other systems, install
  FFmpeg through the system package manager.
- Preserve existing HTML viewing behavior and frontend tests.
- MOV conversion, standalone audio playback, and remote streaming are outside
  this task.

## Acceptance criteria

1. An archived H.264 MP4 produces a separate VP8 WebM, and the original MP4
   remains byte-for-byte unchanged. The archived page plays the WebM while
   offline.
2. An archived WebM plays directly from its local relative path. In both
   playback cases, Play advances the video time and Pause stops it.
3. If FFmpeg is unavailable or conversion fails, Webber logs a warning,
   keeps the original file and its reference, and leaves the page usable.
4. A missing local video reports a media error, and the rest of the archived
   page stays interactive.
