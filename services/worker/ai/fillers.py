"""Filler-word removal: cut "um" and "uh" out of a timeline.

    python -m services.worker.ai.fillers timeline.json

Run it after silence removal and before captions. The default list is English.
"""

import argparse
import json
import math
import re
import sys
from pathlib import Path

from .. import media
from ..render.timeline_to_ffmpeg import TimelineError, clip_duration, video_clips
from . import captions, silence

# um, umm, uhm, uh, uhh, er, erm. "like" is left out: it is usually a real word.
DEFAULT_FILLERS = re.compile(r"u+h*m+|u+h+|e+r+m*")
# Whisper tends to tidy fillers away unless the prompt shows it that they count.
PROMPT = "Umm, so, uh, I was, er, thinking, um, about this."
MIN_PIECE = 0.1  # seconds; shorter leftovers are only a flicker
# A leftover shorter than this with no word in it is the edge of a filler or a pause.
MIN_WORDLESS_PIECE = 0.3


def is_filler(word, extra=None):
    """`extra` replaces the default list when given."""
    bare = word.lower().strip(" .,!?;:-…\"'")
    return bare in extra if extra else bool(DEFAULT_FILLERS.fullmatch(bare))


def sound_span(words, i, levels, threshold_db):
    """Source-time span of words[i], widened to where its sound starts and stops.

    Whisper often ends a drawn-out "um" early. The span grows while the audio
    stays loud, but never into the neighbouring words.
    """
    step = silence.WINDOW_SECONDS
    start, end = words[i]["s"], words[i]["e"]
    lower = words[i - 1]["e"] if i else 0.0
    upper = words[i + 1]["s"] if i + 1 < len(words) else math.inf

    # Move an edge only past windows that were measured and are loud.
    first = k = int(start / step)
    while 0 < k <= len(levels) and levels[k - 1] >= threshold_db and (k - 1) * step >= lower:
        k -= 1
    if k < first:
        start = min(start, k * step)

    last = k = math.ceil(end / step)
    while k < len(levels) and levels[k] >= threshold_db and k * step < upper:
        k += 1
    if k > last:
        end = max(end, min(k * step, upper))
    return start, end


def split_clip(clip, spans):
    """The pieces of `clip` that remain after removing source-time `spans`."""
    ranges = []
    cursor = clip["in"]
    cut = False
    for start, end in sorted(spans):
        start, end = max(start, clip["in"]), min(end, clip["out"])
        if end <= start:
            continue
        cut = True
        if start > cursor:
            ranges.append((cursor, start))
        cursor = max(cursor, end)
    if not cut:
        return [dict(clip)]
    if clip["out"] > cursor:
        ranges.append((cursor, clip["out"]))
    pieces = [{**clip, "in": round(a, 3), "out": round(b, 3)}
              for a, b in ranges if b - a >= MIN_PIECE]
    # A fade belongs to the outer edge only, not to every new cut.
    for i, piece in enumerate(pieces):
        if i > 0:
            piece.pop("fadeIn", None)
        if i < len(pieces) - 1:
            piece.pop("fadeOut", None)
    return pieces


def cut_fillers(timeline, words_by_media, extra=None, levels_by_media=None,
                threshold_db=-35.0):
    """Remove filler words from the video track. Returns the words removed.

    `levels_by_media` (from silence.audio_levels) lets each cut follow the sound.
    """
    clips = video_clips({**timeline, "captions": None})
    levels_by_media = levels_by_media or {}
    spans, kept = {}, {}
    for key, words in words_by_media.items():
        levels = levels_by_media.get(key, [])
        spans[key] = [sound_span(words, i, levels, threshold_db)
                      for i, w in enumerate(words) if is_filler(w["w"], extra)]
        kept[key] = [(w["s"] + w["e"]) / 2 for w in words if not is_filler(w["w"], extra)]
    removed = [w["w"] for c in clips for w in words_by_media.get(c["media"], [])
               if is_filler(w["w"], extra) and w["s"] < c["out"] and w["e"] > c["in"]]
    if not removed:
        return []

    result = []
    position = 0.0
    for clip in clips:
        pieces = split_clip(clip, spans.get(clip["media"], []))
        if pieces != [clip]:
            pieces = [p for p in pieces
                      if p["out"] - p["in"] >= MIN_WORDLESS_PIECE
                      or any(p["in"] <= at < p["out"] for at in kept[clip["media"]])]
        for piece in pieces:
            piece["id"] = f"c{len(result) + 1}"
            piece["start"] = round(position, 3)
            position += clip_duration(piece)
            result.append(piece)
    if not result:
        raise TimelineError("removing these words would leave nothing")
    next(t for t in timeline["tracks"] if t.get("clips"))["clips"] = result
    timeline.pop("captions", None)  # their times no longer match
    return removed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("timeline")
    parser.add_argument("-o", "--output", help="default: update the timeline in place")
    parser.add_argument("--words", help="comma-separated words to cut instead of um/uh/er")
    parser.add_argument("--model", default="small", help="Whisper model (default small)")
    parser.add_argument("--language", help="e.g. en or hi; detected if omitted")
    parser.add_argument("--threshold", type=float, default=-35.0,
                        help="dBFS below which a filler's sound has ended (default -35)")
    args = parser.parse_args(argv)
    path = Path(args.timeline)
    output = Path(args.output) if args.output else path
    extra = {w.strip().lower() for w in args.words.split(",") if w.strip()} if args.words else None
    try:
        timeline = json.loads(path.read_text(encoding="utf-8"))
        had_captions = bool(timeline.get("captions"))
        clips = video_clips({**timeline, "captions": None})
        sources = {m["id"]: m for m in timeline["media"]}
        model = captions.load_model(args.model)
        words, levels = {}, {}
        for key in dict.fromkeys(c["media"] for c in clips):
            source = (path.parent / sources[key]["path"]).resolve()
            if media.probe(source)["has_audio"]:
                words[key] = captions.transcribe(model, source, args.language, prompt=PROMPT)
                levels[key] = silence.audio_levels(source)
        removed = cut_fillers(timeline, words, extra, levels, args.threshold)
    except (media.MediaError, TimelineError) as error:
        sys.exit(str(error))
    output.write_text(json.dumps(timeline, indent=2, ensure_ascii=False), encoding="utf-8")
    listed = ", ".join(w.strip(" .,!?") for w in removed)
    print(f"removed {len(removed)} filler words ({listed or 'none found'}) -> {output}")
    if had_captions and removed:
        print("Old captions were dropped; run the captions step again.")


if __name__ == "__main__":
    main()
