"""Small behavioral checks for caption timing and hand-edited SRT files."""
import importlib.util
import pathlib
import tempfile
import unittest

SOURCE = pathlib.Path(__file__).parents[1] / "studio/captions.py"
spec = importlib.util.spec_from_file_location("captions", SOURCE)
captions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(captions)


def word(start, end, text):
    return {"start": start, "end": end, "word": text}


class CaptionBehavior(unittest.TestCase):
    def test_chinese_clauses_and_silence_keep_real_boundaries(self):
        words = [
            word(0.1, 0.7, "大家好，"),
            word(0.8, 1.3, "今天"),
            word(1.3, 1.7, "讲解"),
            word(1.7, 2.2, "自动字幕。"),
            word(4.0, 4.7, "首先"),
            word(4.7, 5.4, "导入视频。"),
        ]
        result = captions.cues_from_result({"segments": [{"words": words}]})
        self.assertEqual(result, [
            {"start": 0.1, "end": 2.2, "text": "大家好，今天讲解自动字幕"},
            {"start": 4.0, "end": 5.4, "text": "首先导入视频"},
        ])

    def test_technical_identifiers_are_never_split_to_hit_character_limit(self):
        words = [
            word(0, 0.4, "介绍"), word(0.4, 0.6, "G"),
            word(0.6, 0.8, "E"), word(0.8, 1.0, "O，"),
            word(1.0, 1.3, "然后"), word(1.3, 1.5, "llms"),
            word(1.5, 1.6, "."), word(1.6, 1.9, "txt"),
            word(2, 2.2, "和"), word(2.2, 2.6, "HTTP/1.1"),
        ]
        cues = captions.cues_from_result({"segments": [{"words": words}]}, max_chars=6)
        self.assertTrue(any("GEO" in cue["text"] for cue in cues))
        self.assertTrue(any("llms.txt" in cue["text"] for cue in cues))
        self.assertTrue(any("HTTP/1.1" in cue["text"] for cue in cues))
        for cue in cues:
            self.assertIn(cue["start"], [entry["start"] for entry in words])
            self.assertIn(cue["end"], [entry["end"] for entry in words])

    def test_untimed_words_fall_back_to_one_original_segment(self):
        text = "这是没有逐词时间戳的一条很长字幕，需要保留完整时段"
        cues = captions.cues_from_result({"segments": [{"start": 1, "end": 9, "text": text}]}, max_chars=6)
        self.assertEqual(cues, [{"start": 1.0, "end": 9.0, "text": text}])

    def test_zero_duration_chinese_words_keep_all_spoken_text(self):
        words = [word(0, 0, "你"), word(0, 0.4, "知道"),
                 word(0.4, 0.4, "这"), word(0.4, 0.7, "件事"),
                 word(0.7, 0.7, "吗"), word(0.7, 0.7, "？")]
        cues = captions.cues_from_result({"segments": [{
            "start": 0, "end": 0.7, "text": "你知道这件事吗？", "words": words,
        }]})
        self.assertEqual(cues, [{"start": 0.0, "end": 0.7, "text": "你知道这件事吗？"}])

    def test_zero_duration_identifier_piece_is_preserved(self):
        words = [word(0, 0.2, "G"), word(0.2, 0.2, "E"), word(0.2, 0.5, "O")]
        cues = captions.cues_from_result({"segments": [{
            "start": 0, "end": 0.5, "text": "GEO", "words": words,
        }]}, max_chars=2)
        self.assertEqual(cues, [{"start": 0.0, "end": 0.5, "text": "GEO"}])

    def test_unattachable_zero_duration_word_preserves_original_segment(self):
        words = [word(0, 0.2, "你"), word(0.5, 0.5, "知道"), word(0.8, 1, "吗")]
        cues = captions.cues_from_result({"segments": [{
            "start": 0, "end": 1, "text": "你知道吗", "words": words,
        }]}, max_chars=2)
        self.assertEqual(cues, [{"start": 0.0, "end": 1.0, "text": "你知道吗"}])

    def test_short_tail_is_absorbed_but_never_across_real_silence(self):
        prefix = "其实你放一堆markdown文件上去没有什么"
        result = {"segments": [
            {"start": 0, "end": 2, "text": prefix},
            {"start": 2, "end": 2.2, "text": "用"},
            {"start": 2.7, "end": 2.9, "text": "好"},
        ]}
        self.assertEqual(captions.cues_from_result(result), [
            {"start": 0.0, "end": 2.2, "text": prefix + "用"},
            {"start": 2.7, "end": 2.9, "text": "好"},
        ])

    def test_percent_token_keeps_spoken_duration(self):
        result = {"segments": [{"start": 0, "end": 1.2, "text": "对于97%的文件", "words": [
            word(0, 0.2, "对于"), word(0.2, 0.4, "97"),
            word(0.4, 1.0, "%"), word(1.0, 1.1, "的"), word(1.1, 1.2, "文件"),
        ]}]}
        self.assertEqual(captions.cues_from_result(result), [{"start": 0.0, "end": 1.2, "text": "对于97%的文件"}])

    def test_invalid_empty_and_overlapping_segments(self):
        result = {"segments": [
            {"start": 0, "end": 2, "text": "第一句"},
            {"start": 1, "end": 3, "text": "第二句"},
            {"start": 5, "end": 4, "text": "逆序"},
            {"start": float("nan"), "end": 7, "text": "无效"},
            {"start": 8, "end": 9, "text": "  "},
        ]}
        self.assertEqual(captions.cues_from_result(result), [
            {"start": 0.0, "end": 2.0, "text": "第一句"},
            {"start": 2.0, "end": 3.0, "text": "第二句"},
        ])
        self.assertEqual(captions.cues_from_result({"segments": []}), [])

    def test_multiline_srt_round_trip_and_hour_rollover(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "edited.srt"
            original = [{"start": 3599.875, "end": 3601.25, "text": "第一行\nGEO 和 llms.txt"}]
            captions.write_srt(original, path)
            self.assertIn("00:59:59,875 --> 01:00:01,250", path.read_text())
            self.assertEqual(captions.read_srt(path), original)
            captions.write_srt([], path)
            self.assertEqual(captions.read_srt(path), [])

    def test_edited_srt_accepts_bom_crlf_extra_separator_and_nonconsecutive_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "edited.srt"
            path.write_bytes("\ufeff1\r\n00:00:00,000 --> 00:00:01,000\r\n保留繁體\r\n\r\n\r\n3\r\n00:00:02,000 --> 00:00:03,000\r\n第二条\r\n".encode("utf-8"))
            cues = captions.read_srt(path)
            self.assertEqual([cue["text"] for cue in cues], ["保留繁體", "第二条"])

    def test_bad_srt_timecodes_and_overlap_report_errors(self):
        cases = [
            "1\n00:60:00,000 --> 00:61:00,000\n坏时间\n",
            "1\n00:00:02,000 --> 00:00:01,000\n逆序\n",
            "1\n00:00:00,000 --> 00:00:02,000\n前一句\n\n2\n00:00:01,000 --> 00:00:03,000\n后一句\n",
            "1\n00:00:00.000 --> 00:00:01.000\n错误分隔符\n",
            "1\n00:00:00,000 --> 00:00:01,000\n\n",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "bad.srt"
            for case in cases:
                with self.subTest(case=case):
                    path.write_text(case, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        captions.read_srt(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
