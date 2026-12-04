from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assistant"))
import model_client as client


class ModelFallbackTests(unittest.TestCase):
    def route(self, error, prefix=()):
        def generate(model, headers):
            if model == "primary":
                yield from prefix
                raise error
            yield "订阅回答"

        return client.routed(generate, lambda: ("primary", {}))

    @patch.dict("os.environ", WIZARDJ_OPENAI_API_KEY_FILE="configured")
    def test_switch_then_retry_project_on_next_request(self):
        with patch.object(client, "access_token", return_value="token") as auth, \
             patch.object(client, "subscribed_model", return_value="fallback"):
            self.assertEqual(list(self.route(client.QuotaError())), ["订阅回答"])
            self.assertEqual(list(client.routed(lambda model, headers: iter([model]),
                                                lambda: ("primary", {}))), ["primary"])
            auth.assert_called_once()

    @patch.dict("os.environ", WIZARDJ_OPENAI_API_KEY_FILE="configured")
    def test_no_replay_after_output_or_unrelated_error(self):
        with patch.object(client, "access_token") as auth:
            partial = self.route(client.QuotaError(), ["第一段"])
            self.assertEqual(next(partial), "第一段")
            with self.assertRaises(client.QuotaError):
                next(partial)
            with self.assertRaises(client.ModelError):
                list(self.route(client.ModelError("网络异常")))
            auth.assert_not_called()
