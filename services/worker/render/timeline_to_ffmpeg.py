"""Render a timeline JSON document to MP4 with FFmpeg.

    python -m services.worker.render.timeline_to_ffmpeg timeline.json -o cut.mp4

Each clip is rendered to its own segment, then the segments are joined. Memory
use and command length stay constant however many cuts there are. Segment audio
is uncompressed, so no AAC padding builds up at the joins.

Supported now: one video track of back-to-back clips (in, out, speed, volume,
fadeIn, fadeOut, color) and burned-in captions. Anything else is rejected,
never silently dropped.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from .. import media
from . import captions_ass

CLIP_KEYS = {"id", "media", "in", "out", "start", "speed", "volume",
             "fadeIn", "fadeOut", "color", "crop"}


class TimelineError(ValueError):
    pass


def video_clips(timeline):
    """The clips of the video track in play order, after validation."""
    captions = timeline.get("captions")
    if captions:
        if captions.get("style", "karaoke") not in captions_ass.STYLES:
            raise TimelineError(f"unknown caption style {captions['style']!r}")
        if any(not 0 <= w["s"] <= w["e"] for w in captions.get("words", [])):
            raise TimelineError("caption words need 0 <= s <= e")
    tracks = [t for t in timeline.get("tracks", []) if t.get("clips") or t.get("items")]
    if len(tracks) != 1 or tracks[0].get("type") != "video":
        raise TimelineError("exactly one non-empty track, of type video, is supported so far")
    sources = {m["id"]: m for m in timeline["media"]}
    clips = sorted(tracks[0]["clips"], key=lambda c: c["start"])
    position = 0.0
    for clip in clips:
        name = clip.get("id", "?")
        unknown = set(clip) - CLIP_KEYS
        if unknown or clip.get("crop") is not None:
            raise TimelineError(f"clip {name}: unsupported {sorted(unknown) or ['crop']}")
        if clip["media"] not in sources:
            raise TimelineError(f"clip {name}: unknown media {clip['media']}")
        if not 0 <= clip["in"] < clip["out"]:
            raise TimelineError(f"clip {name}: need 0 <= in < out")
        if clip.get("speed", 1) <= 0 or clip.get("volume", 1) < 0:
            raise TimelineError(f"clip {name}: speed must be > 0 and volume >= 0")
        # Starts are rounded to milliseconds, so allow that much error.
        if abs(clip["start"] - position) > 0.005:
            raise TimelineError(f"clip {name}: gaps and overlaps are not supported yet")
        position = clip["start"] + clip_duration(clip)
    return clips


def clip_duration(clip):
    return (clip["out"] - clip["in"]) / clip.get("speed", 1)


def atempo(speed):
    """atempo only goes down to 0.5, so chain it for slower speeds."""
    parts = []
    while speed < 0.5:
        parts.append("atempo=0.5")
        speed /= 0.5
    parts.append(f"atempo={speed:g}")
    return ",".join(parts)


def filters(clip, width, height, fps, subtitles=None):
    """(video filter chain, audio filter chain) for one clip."""
    speed = clip.get("speed", 1)
    length = clip_duration(clip)
    video = [f"setpts=(PTS-STARTPTS)/{speed:g}"]
    audio = ["asetpts=PTS-STARTPTS", atempo(speed), f"volume={clip.get('volume', 1):g}"]
    video += [
        f"scale={width}:{height}:force_original_aspect_ratio=decrease",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
        "setsar=1",
        f"fps={fps}",  # also normalises variable-frame-rate phone footage
    ]
    color = clip.get("color")
    if color:
        if color.get("temp"):
            raise TimelineError("color temperature is not supported yet")
        video.append(f"eq=brightness={color.get('b', 1) - 1:g}"
                     f":contrast={color.get('c', 1):g}:saturation={color.get('s', 1):g}")
    for key, kind, at in (("fadeIn", "in", 0), ("fadeOut", "out", None)):
        fade = clip.get(key)
        if fade:
            begin = max(length - fade, 0) if at is None else at
            video.append(f"fade=t={kind}:st={begin:g}:d={fade:g}")
            audio.append(f"afade=t={kind}:st={begin:g}:d={fade:g}")
    if subtitles:
        # Shift to timeline time so one subtitle file serves every segment.
        # The path is relative: Windows paths are hard to escape in a filter.
        start = f"{clip['start']:.3f}/TB"
        video += [f"setpts=PTS+{start}", f"ass={subtitles}", f"setpts=PTS-{start}"]
    # Make audio exactly as long as video, so sync cannot drift across cuts.
    audio += ["apad", f"atrim=duration={length:.6f}"]
    video.append("format=yuv420p")
    return ",".join(video), ",".join(audio)


def segment_command(clip, path, has_audio, project, output, subtitles=None):
    width, height = project["resolution"]
    video, audio = filters(clip, width, height, project["fps"], subtitles)
    cmd = [media.tool("ffmpeg"), "-v", "error", "-y",
           "-ss", f"{clip['in']:.3f}", "-t", f"{clip['out'] - clip['in']:.3f}",
           "-i", str(path)]
    if not has_audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    source = "0:a:0" if has_audio else "1:a:0"
    cmd += [
        "-filter_complex", f"[0:v:0]{video}[v];[{source}]{audio}[a]",
        "-map", "[v]", "-map", "[a]", "-t", f"{clip_duration(clip):.6f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(output),
    ]
    return cmd


def render(timeline, output, base_dir=".", progress=None):
    clips = video_clips(timeline)
    project = timeline["project"]
    paths = {m["id"]: (Path(base_dir) / m["path"]).resolve() for m in timeline["media"]}
    if Path(output).resolve() in paths.values():
        raise TimelineError("output would overwrite a source file")
    audio = {key: media.probe(paths[key])["has_audio"] for key in {c["media"] for c in clips}}

    captions = timeline.get("captions")
    with tempfile.TemporaryDirectory() as work:
        subtitles = None
        if captions and captions.get("words"):
            subtitles = "captions.ass"
            (Path(work) / subtitles).write_text(
                captions_ass.build(captions, *project["resolution"]), encoding="utf-8")
        for n, clip in enumerate(clips):
            key = clip["media"]
            media.run(segment_command(clip, paths[key], audio[key], project,
                                      Path(work) / f"{n:05d}.mkv", subtitles), cwd=work)
            if progress:
                progress(n + 1, len(clips))
        listing = Path(work) / "segments.txt"
        listing.write_text("".join(f"file '{n:05d}.mkv'\n" for n in range(len(clips))),
                           encoding="utf-8")
        media.run([
            media.tool("ffmpeg"), "-v", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(listing),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(output),
        ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("timeline")
    parser.add_argument("-o", "--output", default="cut.mp4")
    args = parser.parse_args(argv)
    path = Path(args.timeline)
    try:
        timeline = json.loads(path.read_text(encoding="utf-8"))
        render(timeline, args.output, base_dir=path.parent,
               progress=lambda done, total: print(f"\rclip {done}/{total}", end="", flush=True))
    except (media.MediaError, TimelineError) as error:
        sys.exit(str(error))
    print(f"\nwrote {args.output}")


if __name__ == "__main__":
    main()
