import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from neuronews import audio
from neuronews.config import AppConfig
from neuronews.summarize import EpisodeScript, VoiceSegment, build_chapters


class NarratorTest(unittest.TestCase):
    def config(self, narrators):
        root = Path(tempfile.gettempdir())
        return AppConfig(keywords=[], output_dir=root / "out", data_dir=root / "data", narrators=narrators)

    def test_chosen_voices_replace_the_rotation(self):
        voices = audio._daily_kokoro_voice_map(self.config({"voice_a": "am_michael", "host": "af_heart"}))
        self.assertEqual((voices["host"], voices["voice_a"]), ("af_heart", "am_michael"))
        self.assertIn(voices["voice_b"], ["bf_emma", "bf_isabella", "bm_fable", "bm_george"])

    def test_pronunciation_rules_follow_each_voices_accent(self):
        self.assertEqual([audio._kokoro_lang_code(v) for v in ("af_heart", "am_puck", "bf_emma", "bm_george")], ["a", "a", "b", "b"])


class ChapterTest(unittest.TestCase):
    def test_chapters_use_the_measured_segment_starts(self):
        script = EpisodeScript(segments=[
            VoiceSegment("host", "intro", "Hello today."),
            VoiceSegment("voice_a", "detailed", "word " * 600, paper_index=1),
            VoiceSegment("voice_b", "detailed", "word " * 600, paper_index=2),
            VoiceSegment("host", "outro", "Bye."),
        ], transcript_text="")
        chapters = build_chapters(script, wpm=130, segment_starts=[0.2, 3.1, 306.4, 600.0])
        self.assertEqual([(c.chapter_id, c.start_offset_seconds) for c in chapters], [("intro", 0), ("paper-1", 3), ("paper-2", 306)])


if __name__ == "__main__":
    unittest.main()
