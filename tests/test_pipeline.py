import shutil
import struct
import subprocess
import tempfile
import os
import unittest
from pathlib import Path

from services.worker import media
from services.worker.ai import captions, fillers, silence
from services.worker.render import captions_ass
from services.worker.render import timeline_to_ffmpeg as render

INFO = {"duration": 10.0, "width": 1280, "height": 721}


def levels(*spans):
    """levels((1, True), (2, False)): 1 s of speech then 2 s of silence."""
    out = []
    for seconds, loud in spans:
        out += [-10.0 if loud else -80.0] * round(seconds / silence.WINDOW_SECONDS)
    return out


class SilenceTests(unittest.TestCase):
    def test_cuts_middle_silence_and_keeps_padding(self):
        kept = silence.keep_segments(levels((2, True), (3, False), (5, True)), 10.0)
        self.assertEqual(kept, [(0.0, 2.1), (4.9, 10.0)])

    def test_cuts_leading_and_trailing_silence(self):
        kept = silence.keep_segments(levels((2, False), (6, True), (2, False)), 10.0)
        self.assertEqual(kept, [(1.9, 8.1)])

    def test_short_pause_is_kept(self):
        kept = silence.keep_segments(levels((2, True), (0.3, False), (2, True)), 4.3)
        self.assertEqual(kept, [(0.0, 4.3)])

    def test_all_silent_keeps_nothing(self):
        self.assertEqual(silence.keep_segments(levels((5, False)), 5.0), [])

    def test_levels_do_not_depend_on_chunking(self):
        data = struct.pack("<1000h", *([16384] * 1000))
        whole = silence.window_levels([data])
        split = silence.window_levels([data[i:i + 7] for i in range(0, len(data), 7)])
        self.assertEqual(whole, split)
        self.assertAlmostEqual(whole[0], -6.02, places=2)


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.timeline = silence.build_timeline("raw.mp4", INFO, [(0, 2), (4, 10)])

    def test_clips_are_back_to_back(self):
        clips = render.video_clips(self.timeline)
        self.assertEqual([c["start"] for c in clips], [0.0, 2.0])
        self.assertEqual(self.timeline["project"]["resolution"], [1280, 720])

    def test_overlap_is_rejected(self):
        self.timeline["tracks"][0]["clips"][1]["start"] = 1.0
        with self.assertRaises(render.TimelineError):
            render.video_clips(self.timeline)

    def test_unsupported_content_is_rejected(self):
        self.timeline["tracks"].append(
            {"id": "T1", "type": "text", "items": [{"text": "hi"}]})
        with self.assertRaises(render.TimelineError):
            render.video_clips(self.timeline)

    def test_slow_speed_chains_atempo(self):
        self.assertEqual(render.atempo(0.25), "atempo=0.5,atempo=0.5")


def word(text, start, end):
    return {"w": text, "s": start, "e": end}


class CaptionTests(unittest.TestCase):
    def test_words_move_with_the_cuts(self):
        clips = silence.build_timeline("raw.mp4", INFO, [(0, 2), (4, 10)])["tracks"][0]["clips"]
        source = [word("kept", 0.5, 1.0), word("cut", 2.5, 3.0),
                  word("edge", 3.8, 4.4), word("later", 5.0, 5.5)]
        mapped = captions.timeline_words(clips, {"m1": source})
        self.assertEqual(mapped, [word("kept", 0.5, 1.0), word("edge", 2.0, 2.4),
                                  word("later", 3.0, 3.5)])

    def test_speed_scales_word_times(self):
        clip = {"media": "m1", "in": 2, "out": 6, "start": 1, "speed": 2}
        mapped = captions.timeline_words([clip], {"m1": [word("a", 4, 5)]})
        self.assertEqual(mapped, [word("a", 2.0, 2.5)])

    def test_lines_break_at_pauses_and_sentence_ends(self):
        words = [word("Hi.", 0, 0.3), word("Then", 0.4, 0.7), word("wait", 2.0, 2.3)]
        lines = captions_ass.group_lines(words, 36)
        self.assertEqual([[w["w"] for w in line] for line in lines],
                         [["Hi."], ["Then"], ["wait"]])

    def test_karaoke_timing_includes_pauses(self):
        line = [word("a", 1.0, 1.2), word("{b}", 1.5, 2.0)]
        self.assertEqual(captions_ass.line_text(line, "karaoke"),
                         r"{\k20}a{\k30} {\k50}(b)")

    def test_timestamp(self):
        self.assertEqual(captions_ass.timestamp(3661.5), "1:01:01.50")


class FillerTests(unittest.TestCase):
    def setUp(self):
        self.timeline = silence.build_timeline("raw.mp4", INFO, [(0, 4), (6, 10)])

    def spans(self):
        return [(c["in"], c["out"], c["start"])
                for c in self.timeline["tracks"][0]["clips"]]

    def test_recognises_fillers_only(self):
        for text in ("Um,", "uhh", "uhm", "Er...", "erm"):
            self.assertTrue(fillers.is_filler(text), text)
        for text in ("umbrella", "like", "her", "uh-huh", "a"):
            self.assertFalse(fillers.is_filler(text), text)

    def test_cuts_the_word_and_closes_the_gap(self):
        source = [word("So", 0.5, 1.0), word("um,", 1.0, 1.5), word("uh", 5.0, 5.4)]
        removed = fillers.cut_fillers(self.timeline, {"m1": source})
        self.assertEqual(removed, ["um,"])  # "uh" was already cut as silence
        self.assertEqual(self.spans(), [(0, 1.0, 0), (1.5, 4, 1.0), (6, 10, 3.5)])
        render.video_clips(self.timeline)

    def test_filler_at_a_clip_edge_trims_it(self):
        fillers.cut_fillers(self.timeline, {"m1": [word("um", 5.8, 6.5)]})
        self.assertEqual(self.spans(), [(0, 4, 0), (6.5, 10, 4.0)])

    def test_cut_follows_the_sound_but_stops_at_the_next_word(self):
        sound = levels((0.8, False), (0.7, True), (0.5, False))
        words = [word("So", 0, 0.4), word("um", 0.9, 1.1), word("then", 1.7, 1.9)]
        start, end = fillers.sound_span(words, 1, sound, -35)
        self.assertAlmostEqual(start, 0.8)
        self.assertAlmostEqual(end, 1.5)
        words[2] = word("then", 1.3, 1.9)
        self.assertAlmostEqual(fillers.sound_span(words, 1, sound, -35)[1], 1.3)

    def test_wordless_scraps_are_dropped(self):
        source = [word("So", 0.5, 1.0), word("um", 3.0, 3.8)]
        fillers.cut_fillers(self.timeline, {"m1": source})
        self.assertEqual(self.spans(), [(0, 3.0, 0), (6, 10, 3.0)])

    def test_fades_stay_on_the_outer_edges(self):
        clip = {"in": 0, "out": 4, "fadeIn": 0.3, "fadeOut": 0.5}
        first, last = fillers.split_clip(clip, [(1, 2)])
        self.assertEqual(("fadeIn" in first, "fadeOut" in first), (True, False))
        self.assertEqual(("fadeIn" in last, "fadeOut" in last), (False, True))

    def test_nothing_to_remove_leaves_captions(self):
        self.timeline["captions"] = {"words": []}
        self.assertEqual(fillers.cut_fillers(self.timeline, {"m1": []}), [])
        self.assertIn("captions", self.timeline)

    def test_custom_word_list_replaces_the_default(self):
        source = [word("like", 1, 2), word("um", 2, 3)]
        self.assertEqual(fillers.cut_fillers(self.timeline, {"m1": source}, {"like"}), ["like"])


def have(name):
    return bool(os.environ.get(name.upper()) or shutil.which(name))


@unittest.skipUnless(have("ffmpeg") and have("ffprobe"), "FFmpeg not installed")
class EndToEndTests(unittest.TestCase):
    def test_cuts_a_synthetic_clip_within_100ms(self):
        with tempfile.TemporaryDirectory() as work:
            raw, out = Path(work) / "raw.mp4", Path(work) / "cut.mp4"
            # 8 s of video; the tone is muted between 2 s and 5 s.
            media.run([
                media.tool("ffmpeg"), "-v", "error",
                "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=8",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
                "-af", "volume=0:enable='between(t,2,5)'",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(raw),
            ])
            timeline = silence.remove_silences(raw)
            clips = timeline["tracks"][0]["clips"]
            self.assertEqual(len(clips), 2)
            self.assertAlmostEqual(clips[0]["out"], 2.1, delta=0.1)
            self.assertAlmostEqual(clips[1]["in"], 4.9, delta=0.1)
            render.render(timeline, out)
            self.assertAlmostEqual(media.probe(out)["duration"], 5.2, delta=0.15)

            # Captions show up in the second clip, at their timeline time.
            plain = self.bottom_brightness(out, 3.0), self.bottom_brightness(out, 1.0)
            timeline["captions"] = {"style": "plain", "words": [word("HELLO", 2.5, 4.0)]}
            render.render(timeline, out)
            self.assertNotEqual(self.bottom_brightness(out, 3.0), plain[0])
            self.assertEqual(self.bottom_brightness(out, 1.0), plain[1])

    def bottom_brightness(self, path, at):
        """Count of near-white pixels in the caption area of one frame."""
        frame = subprocess.run([
            media.tool("ffmpeg"), "-v", "error", "-ss", str(at), "-i", str(path),
            "-frames:v", "1", "-vf", "crop=iw/2:ih/6:iw/4:ih*0.79",
            "-pix_fmt", "gray", "-f", "rawvideo", "-",
        ], capture_output=True, check=True).stdout
        return sum(p > 235 for p in frame) // 50


if __name__ == "__main__":
    unittest.main()
