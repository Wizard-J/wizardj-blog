from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assistant"))
from practice import Practice
from state import State


class PracticeDayTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.state = State(Path(root.name) / "local.db")
        self.practice = Practice(self.state)
        self.sid = self.state.new_id()

    def test_voice_retries_and_midnight_across_sessions(self):
        with patch("state.now", return_value="2026-11-29T15:59:59+00:00"):
            self.state.save_turn(self.sid, "Yesterday", "Right.")
        with patch("state.now", return_value="2026-11-29T16:00:00+00:00"):
            args = (self.sid, "I go.", "I went.")
            key = self.state.new_id()
            voice_id = self.state.save_turn(*args, practice_key=key)
            self.assertEqual(self.state.save_turn(*args, practice_key=key), voice_id)
            with self.assertRaises(ValueError):
                self.state.save_turn(self.sid, "Changed", "I went.", practice_key=key)
            self.state.save_turn(self.state.new_id(), "Today", "Tell me more.")
        entries = self.practice.day("2026-11-30")["entries"]
        self.assertEqual([(row["user_text"], row["voice"]) for row in entries], [("I go.", 1), ("Today", 0)])
        self.assertEqual(len(self.practice.day("2026-11-29")["entries"]), 1)

    def test_review_reuses_saved_result_and_only_adds_new_material(self):
        with patch("state.now", return_value="2026-11-30T03:00:00+00:00"), \
                patch("practice.complete", side_effect=["First note", "Updated note"]) as generate:
            self.state.save_turn(self.sid, "earlier phrase", "a correction")
            first = self.practice.summarize("2026-11-30")
            self.assertEqual(self.practice.summarize("2026-11-30")["note"], first["note"])
            self.state.save_turn(self.sid, "new phrase", "a new correction")
            second = self.practice.summarize("2026-11-30")
            self.assertEqual(second["note"], "Updated note")
            self.assertEqual(generate.call_count, 2)
            payload = generate.call_args.args[0][-1]["content"]
            self.assertIn("First note", payload)
            self.assertIn("new phrase", payload)
            self.assertNotIn("earlier phrase", payload)
