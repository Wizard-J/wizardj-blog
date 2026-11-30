from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assistant"))
import voice_search as voice


class VoiceSearchTests(unittest.TestCase):
    def search(self, items):
        with patch.object(voice, "response_settings", return_value=("model", {})), \
             patch.object(voice, "consume", return_value=iter([items])) as consume:
            result = voice.search_public_web({"query": "  最新发布  "})
        payload = consume.call_args.args[0]
        self.assertEqual(payload["tools"], [{"type": "web_search"}])
        self.assertEqual(payload["input"], "最新发布")
        return result

    def test_requires_completed_lookup_and_public_citation(self):
        call = {"type": "web_search_call", "status": "completed"}
        url = "https://example.org/releases"
        note = {"type": "url_citation", "title": "发布记录", "url": url}
        block = {"type": "output_text", "text": "已核实", "annotations": [note, note, {**note, "url": "file:///tmp/a"}]}
        message = {"type": "message", "content": [block]}
        self.assertEqual(self.search([call, message]), {"answer": "已核实", "sources": [{"title": "发布记录", "url": url}]})
        with self.assertRaises(voice.ModelError):
            self.search([message])
        block["annotations"] = []
        with self.assertRaises(voice.ModelError):
            self.search([call, message])

    def test_rejects_extra_private_context_before_model_call(self):
        with patch.object(voice, "response_settings") as settings, self.assertRaises(ValueError):
            voice.search_public_web({"query": "公开问题", "transcript": "private"})
        settings.assert_not_called()
