import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scriptcut import editor, exporters, paths, server


def word(text, start, end, status="keep", reason=None, wid=None):
    return {
        "id": wid or f"w{start}",
        "text": text,
        "start": start,
        "end": end,
        "prob": 0.9,
        "status": status,
        "reason": reason,
        "retakeGroupId": None,
    }


def gap(start, end, status="cut", gid=None):
    return {
        "id": gid or f"g{start}",
        "kind": "gap",
        "text": "",
        "start": start,
        "end": end,
        "duration": end - start,
        "status": status,
        "reason": "silence" if status == "cut" else None,
        "retakeGroupId": None,
    }


class Fillers(unittest.TestCase):
    def test_single_word_fillers(self):
        tokens = [word("Um,", 0, 0.2), word("hello", 0.3, 0.6), word("UH", 0.7, 0.9)]
        out = editor.apply_fillers(tokens, ["um", "uh", "hmm"])
        self.assertEqual([t["status"] for t in out], ["cut", "keep", "cut"])
        self.assertEqual(out[0]["reason"], "filler")

    def test_multi_word_filler(self):
        tokens = [word("you", 0, 0.2), word("know", 0.2, 0.4), word("this", 0.5, 0.8)]
        out = editor.apply_fillers(tokens, ["you know", "um"])
        self.assertEqual([t["status"] for t in out], ["cut", "cut", "keep"])
        self.assertTrue(all(t["reason"] == "filler" for t in out[:2]))

    def test_manual_keep_is_preserved(self):
        tokens = [word("um", 0, 0.2, status="keep", reason="manual")]
        out = editor.apply_fillers(tokens, ["um"])
        self.assertEqual(out[0]["status"], "keep")
        self.assertEqual(out[0]["reason"], "manual")


class Retakes(unittest.TestCase):
    def phrase(self, words, t0=0.0):
        tokens = []
        t = t0
        for i, text in enumerate(words):
            tokens.append(word(text, t, t + 0.25, wid=f"w{t0}-{i}"))
            t += 0.3
        return tokens

    def test_repeated_sentence_flags_earlier_take(self):
        first = ["today", "we", "are", "going", "to", "talk", "about", "cameras"]
        second = ["today", "we", "are", "going", "to", "talk", "about", "cameras"]
        tokens = self.phrase(first, 0) + self.phrase(second, 4.0)
        out = editor.detect_retakes(tokens, threshold=0.82, window_sec=8.0)
        flagged = [t for t in out if t.get("reason") == "retake"]
        self.assertTrue(flagged)
        self.assertTrue(all(t["status"] == "keep" for t in flagged))
        groups = {t["retakeGroupId"] for t in flagged}
        self.assertEqual(len(groups), 1)
        self.assertTrue(all(t["start"] < 4.0 for t in flagged))

    def test_stopword_only_repeat_is_not_a_retake(self):
        tokens = self.phrase(["and", "then", "and", "then", "and", "then", "and", "then"], 0)
        tokens += self.phrase(["and", "then", "and", "then", "and", "then", "and", "then"], 3.0)
        out = editor.detect_retakes(tokens, threshold=0.8, window_sec=8.0)
        self.assertFalse(any(t.get("reason") == "retake" for t in out))

    def test_short_phrase_is_not_a_retake(self):
        tokens = self.phrase(["I", "think", "so"], 0) + self.phrase(["I", "think", "so"], 2.0)
        out = editor.detect_retakes(tokens, threshold=0.8, window_sec=8.0)
        self.assertFalse(any(t.get("reason") == "retake" for t in out))

    def test_already_cut_words_are_skipped(self):
        first = self.phrase(["today", "we", "are", "going", "to", "talk", "about", "cameras"], 0)
        for t in first:
            t["status"] = "cut"
            t["reason"] = "manual"
        second = self.phrase(["today", "we", "are", "going", "to", "talk", "about", "cameras"], 4.0)
        out = editor.detect_retakes(first + second, threshold=0.82, window_sec=8.0)
        self.assertFalse(any(t.get("reason") == "retake" for t in out))

    def test_overlapping_matches_share_one_group(self):
        a = self.phrase(["please", "open", "the", "camera", "settings", "panel", "right", "now"], 0)
        b = self.phrase(["please", "open", "the", "camera", "settings", "panel", "right", "now"], 3.5)
        out = editor.detect_retakes(a + b, threshold=0.8, window_sec=10)
        groups = {t["retakeGroupId"] for t in out if t.get("retakeGroupId")}
        self.assertEqual(len(groups), 1)


class Padding(unittest.TestCase):
    def test_overlap_after_padding_merges(self):
        tokens = [
            word("one", 0.0, 0.4),
            gap(0.4, 0.7, status="cut"),
            word("two", 0.7, 1.1),
        ]
        kept = editor.kept_segments(tokens, 1.2, {"preMs": 200, "postMs": 200}, 0.0, "30")
        self.assertEqual(len(kept), 1)
        self.assertGreater(kept[0]["endFrame"], kept[0]["startFrame"])

    def test_micro_gap_merge(self):
        tokens = [
            word("one", 0.0, 0.4),
            gap(0.4, 0.48, status="cut"),
            word("two", 0.48, 0.9),
        ]
        kept = editor.kept_segments(tokens, 1.0, {"preMs": 0, "postMs": 0}, 0.12, "30")
        self.assertEqual(len(kept), 1)

    def test_manual_cut_is_removed_from_kept(self):
        tokens = [
            word("keep", 0.0, 0.4),
            word("drop", 0.5, 0.9, status="cut", reason="manual"),
            word("keep2", 1.0, 1.4),
        ]
        kept = editor.kept_segments(tokens, 1.5, {"preMs": 0, "postMs": 0}, 0.05, "30")
        self.assertEqual(len(kept), 2)
        self.assertLess(kept[0]["end"], 0.55)
        self.assertGreater(kept[1]["start"], 0.9)

    def test_empty_kept_is_safe(self):
        tokens = [word("x", 0, 0.2, status="cut", reason="manual")]
        kept = editor.kept_segments(tokens, 1.0, {"preMs": 80, "postMs": 80}, 0.12, "30")
        self.assertEqual(kept, [])
        stats = editor.stats_for(kept, 1.0)
        self.assertEqual(stats["keptDuration"], 0)
        self.assertEqual(stats["cutPercent"], 100)
        self.assertTrue(all(v == v for v in stats.values()))


class Captions(unittest.TestCase):
    def test_retiming_uses_frame_rounded_offsets(self):
        tokens = [
            word("Hello", 0.0, 0.4),
            word("cutme", 0.5, 0.9, status="cut", reason="manual"),
            word("world", 1.0, 1.4),
        ]
        kept = editor.kept_segments(tokens, 1.5, {"preMs": 0, "postMs": 0}, 0.0, "30")
        caps = editor.retime_kept_words(tokens, kept, "30")
        self.assertEqual([c["text"] for c in caps], ["Hello", "world"])
        fps = editor.exact_fps("30")
        first_dur = (kept[0]["endFrame"] - kept[0]["startFrame"]) / fps
        self.assertAlmostEqual(caps[0]["start"], 0.0, places=5)
        self.assertGreaterEqual(caps[1]["start"] + 1e-9, first_dur - 0.05)
        self.assertLessEqual(caps[1]["end"], first_dur + (kept[1]["endFrame"] - kept[1]["startFrame"]) / fps + 1e-6)
        srt = exporters.build_srt(caps)
        self.assertIn("Hello", srt)
        self.assertIn("world", srt)
        self.assertNotIn("cutme", srt)

    def test_empty_captions(self):
        self.assertEqual(editor.retime_kept_words([], [], "30"), [])
        self.assertEqual(exporters.build_srt([]), "")
        self.assertTrue(exporters.build_vtt([]).startswith("WEBVTT"))


class SilenceRefine(unittest.TestCase):
    def test_rms_does_not_undo_silence_cuts(self):
        tokens = [gap(0.4, 1.2, status="cut")]
        rms = [-20.0] * 80
        out = editor.refine_gaps_with_rms(tokens, rms, 0.02, 2.0, min_silence=0.4)
        self.assertEqual(out[0]["status"], "cut")
        self.assertEqual(out[0]["reason"], "silence")

    def test_rms_cuts_silent_keep_gap(self):
        tokens = [gap(0.4, 1.2, status="keep")]
        rms = [-50.0] * 80
        out = editor.refine_gaps_with_rms(tokens, rms, 0.02, 2.0, min_silence=0.4)
        self.assertEqual(out[0]["status"], "cut")
        self.assertEqual(out[0]["reason"], "silence")

    def test_rms_leaves_manual_keep(self):
        tokens = [gap(0.4, 1.2, status="keep")]
        tokens[0]["reason"] = "manual"
        rms = [-50.0] * 80
        out = editor.refine_gaps_with_rms(tokens, rms, 0.02, 2.0, min_silence=0.4)
        self.assertEqual(out[0]["status"], "keep")
        self.assertEqual(out[0]["reason"], "manual")


class Silent(unittest.TestCase):
    def test_no_speech_clip(self):
        tokens = editor.interleave_gaps([], 2.0, 0.4)
        self.assertEqual(len(tokens), 1)
        self.assertEqual(tokens[0]["kind"], "gap")
        kept = editor.kept_segments(tokens, 2.0, {"preMs": 0, "postMs": 0}, 0.12, "30")
        stats = editor.stats_for(kept, 2.0)
        self.assertTrue(stats["cutPercent"] == stats["cutPercent"])
        xml = exporters.build_xmeml(kept, {"filename": "silent.mp4", "duration": 2.0, "fps": "30", "hasVideo": True})
        js = exporters.build_json_cutlist(kept, 2.0)
        self.assertNotIn("NaN", xml)
        self.assertNotIn("NaN", js)

    def test_zero_duration_stats(self):
        stats = editor.stats_for([], 0)
        self.assertEqual(stats["cutPercent"], 0)
        self.assertEqual(exporters.build_json_cutlist([], 0).strip(), "[]")


class ProbeAndFlags(unittest.TestCase):
    STDERR = """
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'clip.mp4':
  Duration: 00:00:12.34, start: 0.000000, bitrate: 1234 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 1920x1080 [SAR 1:1 DAR 16:9], 29.97 fps, 29.97 tbr, 30k tbn
  Stream #0:1[0x2](und): Audio: aac (LC), 48000 Hz, stereo, fltp, 128 kb/s
    Side data:
      displaymatrix: rotation of -90.00 degrees
"""

    def test_parse_ffmpeg_stderr(self):
        info = exporters.parse_ffmpeg_stderr(self.STDERR)
        self.assertAlmostEqual(info["duration"], 12.34, places=2)
        self.assertTrue(info["hasVideo"])
        self.assertTrue(info["hasAudio"])
        self.assertEqual(info["rotation"], -90)
        self.assertEqual((info["width"], info["height"]), (1080, 1920))
        self.assertAlmostEqual(info["fps"], 30000 / 1001, places=3)

    def test_audio_only_stderr(self):
        text = "Duration: 00:01:02.00, start: 0.0\nStream #0:0: Audio: mp3, 44100 Hz, stereo\n"
        info = exporters.parse_ffmpeg_stderr(text)
        self.assertFalse(info["hasVideo"])
        self.assertTrue(info["hasAudio"])
        self.assertAlmostEqual(info["duration"], 62.0, places=2)

    def test_ffmpeg_major_and_flags(self):
        self.assertEqual(exporters.parse_ffmpeg_major("ffmpeg version 6.1.1 Copyright"), 6)
        self.assertEqual(exporters.parse_ffmpeg_major("ffmpeg version 7.1-essentials"), 7)
        self.assertEqual(exporters.parse_ffmpeg_major("ffmpeg version 9.0.2-essentials_build"), 9)
        self.assertEqual(exporters.filter_complex_args(6, "f.txt"), ["-filter_complex_script", "f.txt"])
        self.assertEqual(exporters.filter_complex_args(7, "f.txt"), ["-/filter_complex", "f.txt"])
        self.assertEqual(exporters.filter_complex_args(9, "f.txt"), ["-/filter_complex", "f.txt"])

    def test_filter_graph_has_setpts_and_yuv(self):
        kept = [{"start": 0.0, "end": 1.0, "startFrame": 0, "endFrame": 30}]
        graph = exporters.build_filter_graph(kept, True, True)
        self.assertIn("setpts=PTS-STARTPTS", graph)
        self.assertIn("asetpts=PTS-STARTPTS", graph)
        self.assertIn("format=yuv420p", graph)
        audio = exporters.build_filter_graph(kept, False, True)
        self.assertIn("concat=n=1:v=0:a=1", audio)
        with self.assertRaises(Exception):
            exporters.build_filter_graph(kept, True, False)
        with self.assertRaises(Exception):
            exporters.build_filter_graph([], True, True)


class Xml(unittest.TestCase):
    def test_ntsc_rules_and_pathurl(self):
        kept = [{"start": 0, "end": 1, "startFrame": 0, "endFrame": 30}]
        xml = exporters.build_xmeml(kept, {
            "filename": "a&b.mp4",
            "sourcePath": r"D:\clips\a&b #1?.mp4",
            "duration": 2,
            "fps": "29.97",
            "hasVideo": True,
            "width": 1280,
            "height": 720,
        })
        self.assertIn("<timebase>30</timebase>", xml)
        self.assertIn("<ntsc>TRUE</ntsc>", xml)
        self.assertIn("%26", xml)
        self.assertIn("%23", xml)
        self.assertIn("%3F", xml)
        self.assertNotIn("a&b.mp4", xml.split("<pathurl>")[1].split("</pathurl>")[0].replace("%26", ""))
        xml24 = exporters.build_xmeml(kept, {"filename": "x.mp4", "duration": 1, "fps": "23.976", "hasVideo": True})
        self.assertIn("<timebase>24</timebase>", xml24)
        self.assertIn("<ntsc>TRUE</ntsc>", xml24)

    def test_fcpxml_rational_times(self):
        kept = [{"start": 0, "end": 1, "startFrame": 0, "endFrame": 30}]
        fc = exporters.build_fcpxml(kept, {"filename": "x.mp4", "duration": 2, "fps": "29.97", "hasVideo": True})
        self.assertIn("1001/30000s", fc)
        self.assertIn('frameDuration="1001/30000s"', fc)
        fc24 = exporters.build_fcpxml(kept, {"filename": "x.mp4", "duration": 2, "fps": "23.976", "hasVideo": True})
        self.assertIn("1001/24000s", fc24)
        fc30 = exporters.build_fcpxml(kept, {"filename": "x.mp4", "duration": 2, "fps": "30", "hasVideo": True})
        self.assertIn("1/30s", fc30)

    def test_escape_xml(self):
        self.assertEqual(exporters.escape_xml('A&B<C>"D\''), "A&amp;B&lt;C&gt;&quot;D&apos;")
        url = exporters.encode_path_url(r"C:\Media\file & more.mp4")
        self.assertTrue(url.startswith("file://localhost/"))
        self.assertIn("%26", url)


class Paths(unittest.TestCase):
    def test_source_web_and_icon_resolve(self):
        self.assertTrue(os.path.isfile(os.path.join(paths.web_dir(), "index.html")))
        self.assertFalse(paths.is_frozen())
        icon = paths.icon_path()
        if icon:
            self.assertTrue(icon.lower().endswith(".ico"))
            self.assertTrue(os.path.isfile(icon))


class Ranges(unittest.TestCase):
    def test_open_bounded_suffix_and_416(self):
        self.assertEqual(server.parse_byte_range("", 100), (0, 99, False))
        self.assertEqual(server.parse_byte_range("bytes=10-", 100), (10, 99, True))
        self.assertEqual(server.parse_byte_range("bytes=10-19", 100), (10, 19, True))
        self.assertEqual(server.parse_byte_range("bytes=-10", 100), (90, 99, True))
        self.assertIsNone(server.parse_byte_range("bytes=200-300", 100))
        self.assertIsNone(server.parse_byte_range("bytes=-0", 100))


if __name__ == "__main__":
    unittest.main()
