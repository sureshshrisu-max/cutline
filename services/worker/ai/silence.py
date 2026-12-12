"""Silence removal: raw footage -> timeline JSON that skips the quiet parts.

    python -m services.worker.ai.silence raw.mp4 -o timeline.json
"""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from .. import media

SAMPLE_RATE = 16000
WINDOW_SECONDS = 0.02


def window_levels(chunks, window=int(SAMPLE_RATE * WINDOW_SECONDS)):
    """RMS level in dBFS of each window, from an iterable of s16le byte chunks.

    Works chunk by chunk so that long recordings are never held in memory.
    """
    window_bytes = window * 2
    buffer = b""
    levels = []
    for chunk in chunks:
        buffer += chunk
        whole = len(buffer) // window_bytes * window_bytes
        if not whole:
            continue
        samples = np.frombuffer(buffer[:whole], dtype="<i2").astype(np.float64)
        rms = np.sqrt(np.mean(samples.reshape(-1, window) ** 2, axis=1))
        levels.extend(20 * np.log10(np.maximum(rms, 1e-3) / 32768))
        buffer = buffer[whole:]
    return levels


def keep_segments(levels, duration, threshold_db=-35.0, min_silence=0.5,
                  padding=0.1, window_seconds=WINDOW_SECONDS):
    """(start, end) ranges to keep, in seconds.

    A run of quiet windows is cut only if it lasts at least `min_silence`.
    `padding` is left on each side that touches speech, so words are not clipped.
    """
    silences = []
    start = None
    for i, level in enumerate([*levels, float("inf")]):  # sentinel ends a last run
        quiet = level < threshold_db
        if quiet and start is None:
            start = i
        elif not quiet and start is not None:
            begin = start * window_seconds
            end = duration if i == len(levels) else i * window_seconds
            if end - begin >= min_silence:
                silences.append((begin, end))
            start = None

    kept = []
    cursor = 0.0
    for begin, end in silences:
        cut_from = begin + padding if begin > 0 else 0.0
        cut_to = end - padding if end < duration else duration
        if cut_to <= cut_from:
            continue
        if cut_from > cursor:
            kept.append((cursor, cut_from))
        cursor = cut_to
    if duration > cursor:
        kept.append((cursor, duration))
    return [(round(a, 3), round(b, 3)) for a, b in kept]


def audio_levels(path):
    cmd = [
        media.tool("ffmpeg"), "-v", "error", "-i", str(path),
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-",
    ]
    # stderr goes to a file: an unread pipe could fill up and stall ffmpeg.
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors) as proc:
            levels = window_levels(iter(lambda: proc.stdout.read(1 << 16), b""))
        if proc.returncode != 0:
            errors.seek(0)
            raise media.MediaError(errors.read().decode(errors="replace")[-2000:])
    return levels


def build_timeline(path, info, segments, fps=30):
    clips = []
    position = 0.0
    for n, (begin, end) in enumerate(segments, 1):
        clips.append({"id": f"c{n}", "media": "m1", "in": begin, "out": end,
                      "start": round(position, 3), "speed": 1, "volume": 1})
        position += end - begin
    # H.264 needs even dimensions.
    resolution = [info["width"] // 2 * 2, info["height"] // 2 * 2]
    return {
        "project": {"id": "p1", "fps": fps, "resolution": resolution},
        "media": [{"id": "m1", "path": str(Path(path).resolve()),
                   "duration": info["duration"]}],
        "tracks": [{"id": "V1", "type": "video", "clips": clips}],
    }


def remove_silences(path, fps=30, **options):
    info = media.probe(path)
    if not info["has_video"]:
        raise media.MediaError(f"{path} has no video stream")
    if not info["has_audio"]:
        raise media.MediaError(f"{path} has no audio track, so there is nothing to detect")
    segments = keep_segments(audio_levels(path), info["duration"], **options)
    if not segments:
        raise media.MediaError("The whole file is below the threshold; try a lower --threshold")
    return build_timeline(path, info, segments, fps)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input")
    parser.add_argument("-o", "--output", default="timeline.json")
    parser.add_argument("--threshold", type=float, default=-35.0, help="dBFS (default -35)")
    parser.add_argument("--min-silence", type=float, default=0.5, help="seconds (default 0.5)")
    parser.add_argument("--padding", type=float, default=0.1, help="seconds (default 0.1)")
    parser.add_argument("--fps", type=int, default=30)
    args = parser.parse_args(argv)
    try:
        timeline = remove_silences(
            args.input, fps=args.fps, threshold_db=args.threshold,
            min_silence=args.min_silence, padding=args.padding)
    except media.MediaError as error:
        sys.exit(str(error))
    Path(args.output).write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    clips = timeline["tracks"][0]["clips"]
    kept = sum(c["out"] - c["in"] for c in clips)
    total = timeline["media"][0]["duration"]
    print(f"{len(clips)} clips, {kept:.1f}s of {total:.1f}s kept -> {args.output}")


if __name__ == "__main__":
    main()
