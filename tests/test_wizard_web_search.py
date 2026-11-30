from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assistant"))
import wizard_tools as wizard


class WizardSearchTests(unittest.TestCase):
    url = "https://example.org/releases/v1"

    def run_response(self, body):
        message = {"type": "message", "content": [{
            "type": "output_text", "text": body,
            "annotations": [{"type": "url_citation", "title": "发布页", "url": url}
                            for url in (self.url, self.url, "javascript:alert(1)")],
        }]}
        call = {"type": "web_search_call", "status": "completed", "action": {"type": "open_page"}}
        with patch.object(wizard, "response_settings", return_value=("model", {})), \
             patch.object(wizard, "consume", return_value=iter([body, [call, message]])) as consume:
            chunks = list(wizard.wizard_stream([], None))
        tools = consume.call_args.args[0]["tools"]
        self.assertIn({"type": "web_search"}, tools)
        names = [tool["name"] for tool in tools[0]["tools"]]
        self.assertIn("searchSiteArticles", names)
        self.assertNotIn("webSearch", names)
        metadata, = [chunk.data for chunk in chunks if isinstance(chunk, wizard.SearchUpdate)]
        self.assertEqual(metadata["results"], [{"title": "发布页", "url": self.url}])
        self.assertEqual(metadata["actions"], ["open_page"])
        return "".join(chunk for chunk in chunks if isinstance(chunk, str))

    def test_annotation_only_becomes_clickable(self):
        self.assertIn("[来源 1](" + self.url + ")", self.run_response("已发布。"))

    def test_preserve_existing_inline_link(self):
        body = "已发布。[发布页](" + self.url + ")"
        self.assertEqual(self.run_response(body), body)
