from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assistant"))
from frontier_runner import FrontierRunner
from frontier_schedule import BEIJING


class FrontierTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runner = FrontierRunner(self.tmp.name, Lock())
        self.schedule = self.runner.schedule
        self.at = datetime(2026, 11, 27, 7, tzinfo=BEIJING)
        self.schedule.configure(True, self.at.replace(hour=6))

    def test_schedule_busy_restart_and_pause(self):
        with patch.object(self.runner, "start", side_effect=BlockingIOError):
            self.schedule.tick(self.at)
        self.assertEqual(self.schedule.settings()["next"], self.at.isoformat())
        with patch.object(self.runner, "start") as start:
            self.schedule.tick(self.at)
            self.schedule.tick(self.at)
            start.assert_called_once()
            self.assertEqual(start.call_args.kwargs["edition"], "2026-11-27")
        other = FrontierRunner(self.tmp.name, Lock())
        self.assertEqual(other.schedule.settings()["next"], self.at.replace(day=28).isoformat())
        other.schedule.configure(False)
        with patch.object(self.runner, "start") as start:
            self.schedule.tick(self.at.replace(day=29))
            start.assert_not_called()

    def run_pipeline(self, issues, scheduled=True):
        source = Mock()
        source.candidate.url = "https://example.org/story"
        with patch("frontier_runner.Thread") as worker, patch("frontier_runner.collect_sources", return_value=[source]), \
             patch("frontier_runner.generate_article", return_value=("测试稿件", source.candidate.url)), \
             patch("frontier_runner.revise_article", return_value=("修订稿件", source.candidate.url)), \
             patch("frontier_runner.review_article", return_value=issues):
            state = self.runner.start(generation=self.schedule.settings()["generation"] if scheduled else None)
            self.runner._run(*worker.call_args.kwargs["args"])
        return self.runner.status(state["id"])

    def test_publication_requires_enabled_schedule_and_passed_review(self):
        self.runner.publish = Mock()
        self.assertEqual(self.run_pipeline(["证据不足"])["stage"], "待人工复核")
        self.assertEqual(self.run_pipeline([], scheduled=False)["stage"], "待发布")
        self.runner.publish.assert_not_called()
        self.assertEqual(self.run_pipeline([])["stage"], "已发布")
        self.runner.publish.assert_called_once()

    def test_failed_publish_preserves_draft(self):
        from publisher import PublishError
        self.runner.publish = Mock(side_effect=PublishError("构建失败"))
        state = self.run_pipeline([])
        self.assertEqual(state["status"], "done")
        self.assertEqual(state["error"], "构建失败")
        self.assertTrue(self.runner.download(state["id"])[1])
