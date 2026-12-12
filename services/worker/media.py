"""Thin wrappers around the ffmpeg and ffprobe binaries."""

import json
import os
import shutil
import subprocess


class MediaError(RuntimeError):
    pass


def tool(name):
    """Path to ffmpeg/ffprobe. The FFMPEG / FFPROBE env vars override PATH."""
    path = os.environ.get(name.upper()) or shutil.which(name)
    if not path:
        raise MediaError(
            f"{name} not found. Install FFmpeg and put it on PATH, "
            f"or set the {name.upper()} environment variable."
        )
    return path


def run(cmd, cwd=None):
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", cwd=cwd)
    if proc.returncode != 0:
        raise MediaError(f"{os.path.basename(cmd[0])} failed:\n{proc.stderr[-2000:]}")
    return proc.stdout


def probe(path):
    """Return {"duration", "width", "height", "has_video", "has_audio"}."""
    out = run([
        tool("ffprobe"), "-v", "error",
        "-show_entries", "format=duration:stream=codec_type,width,height",
        "-of", "json", str(path),
    ])
    data = json.loads(out)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    return {
        "duration": float(data["format"]["duration"]),
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "has_video": video is not None,
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }
