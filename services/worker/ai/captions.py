"""Auto captions: add word-timed captions to a timeline using faster-whisper.

    python -m services.worker.ai.captions timeline.json

Words are stored in timeline time, so run this after cutting. If you change the
clips afterwards, run it again.
"""

import argparse
import json
import sys
from pathlib import Path

from .. import media
from ..render import captions_ass
from ..render.timeline_to_ffmpeg import TimelineError, clip_duration, video_clips


def timeline_words(clips, words_by_media):
    """Map words from source time to timeline time, dropping words that were cut.

    A word belongs to the clip that holds its midpoint, so a word clipped by a
    cut appears once, trimmed to the clip.
    """
    result = []
    for clip in clips:
        speed = clip.get("speed", 1)
        for word in words_by_media.get(clip["media"], []):
            if not clip["in"] <= (word["s"] + word["e"]) / 2 < clip["out"]:
                continue
            begin = clip["start"] + (max(word["s"], clip["in"]) - clip["in"]) / speed
            end = clip["start"] + (min(word["e"], clip["out"]) - clip["in"]) / speed
            end = min(end, clip["start"] + clip_duration(clip))
            result.append({"w": word["w"], "s": round(begin, 3), "e": round(end, 3)})
    return result


def load_model(name):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise media.MediaError("faster-whisper is not installed: pip install faster-whisper")
    return WhisperModel(name, device="cpu", compute_type="int8")


def transcribe(model, path, language=None, prompt=None):
    """[{"w", "s", "e"}] in source time."""
    segments, _ = model.transcribe(
        str(path), language=language, word_timestamps=True, vad_filter=True,
        initial_prompt=prompt)
    return [{"w": w.word.strip(), "s": float(w.start), "e": float(w.end)}
            for segment in segments for w in segment.words or [] if w.word.strip()]


def add_captions(timeline, transcriber, base_dir=".", style="karaoke"):
    """Set timeline["captions"]. `transcriber(path)` returns words in source time."""
    clips = video_clips({**timeline, "captions": None})  # replace any old captions
    sources = {m["id"]: m for m in timeline["media"]}
    words = {}
    for key in dict.fromkeys(c["media"] for c in clips):
        path = (Path(base_dir) / sources[key]["path"]).resolve()
        if not media.probe(path)["has_audio"]:
            continue
        words[key] = transcriber(path)
    mapped = timeline_words(clips, words)
    if not mapped:
        raise media.MediaError("No speech found, so no captions were added")
    timeline["captions"] = {"track": "C1", "style": style, "words": mapped}
    return timeline


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("timeline")
    parser.add_argument("-o", "--output", help="default: update the timeline in place")
    parser.add_argument("--model", default="small", help="Whisper model (default small)")
    parser.add_argument("--language", help="e.g. en or hi; detected if omitted")
    parser.add_argument("--style", choices=captions_ass.STYLES, default="karaoke")
    args = parser.parse_args(argv)
    path = Path(args.timeline)
    output = Path(args.output) if args.output else path
    try:
        timeline = json.loads(path.read_text(encoding="utf-8"))
        model = load_model(args.model)
        add_captions(timeline, lambda source: transcribe(model, source, args.language),
                     base_dir=path.parent, style=args.style)
    except (media.MediaError, TimelineError) as error:
        sys.exit(str(error))
    output.write_text(json.dumps(timeline, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(timeline['captions']['words'])} words -> {output}")


if __name__ == "__main__":
    main()
