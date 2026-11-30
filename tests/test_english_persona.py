from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assistant"))
with patch.dict("os.environ", WIZARDJ_INTERNAL_TOKEN_FILE="/dev/null"):
    from server import Handler, configure
from login import return_target


class EnglishPersonaTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "published-articles").mkdir()
        self.handler = object.__new__(Handler)
        self.handler.server = SimpleNamespace()
        configure(self.handler.server, root / "state" / "assistant.sqlite3")
        self.handler.path = "/assistant/api/realtime?persona=english"
        self.assertTrue(self.handler.select_persona("persona=english"))

    def test_role_isolation_and_login_return(self):
        state = self.handler.persona.state
        sid = state.new_id()
        state.save_turn(sid, "Hello", "How was your day?")
        for name in ("munger", "wizard"):
            self.assertIsNone(self.handler.server.personas[name].state.session(sid))
        self.assertEqual(self.handler.munger_background(), "")
        target = "/assistant/?persona=english"
        self.assertEqual(return_target(target), target)
        self.handler.send_error = Mock()
        for endpoint in ("publish", "voice-search", "drafts"):
            self.handler.path = "/assistant/api/" + endpoint
            self.assertFalse(self.handler.select_persona("persona=english"))
            self.handler.send_error.assert_called_with(403)

    def test_english_voice_uses_own_context_and_bilingual_transcription(self):
        self.handler.persona.state.set_context("Practice ordering coffee")
        with patch.dict("os.environ", WIZARDJ_OPENAI_API_KEY_FILE="test"), \
             patch("server.response_settings", return_value=("model", {})), \
             patch("server.request", return_value=BytesIO(b"v=0\r\n")) as request:
            self.handler.realtime("v=0\r\n")
        body = request.call_args.args[1].decode()
        config = json.loads(body.split("application/json\r\n\r\n")[1].split("\r\n")[0])
        self.assertIn("Practice ordering coffee", config["instructions"])
        self.assertIn("Nora", config["instructions"])
        self.assertNotIn("芒格", config["instructions"])
        self.assertNotIn("language", config["audio"]["input"]["transcription"])
        self.assertEqual(config["audio"]["input"]["turn_detection"]["eagerness"], "low")
        self.assertEqual(config["audio"]["output"]["voice"], "shimmer")
