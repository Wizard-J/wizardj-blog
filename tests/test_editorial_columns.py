"""Exercise the scheduled editorial pipeline with a private Hugo release target."""
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "assistant"))

from catalog import ORIGIN
from frontier import Candidate, Source, collect_sources
from frontier_runner import FrontierRunner
from frontier_schedule import BEIJING
from publisher import Publisher


class ColumnTests(unittest.TestCase):
    columns = {
        "frontier": ("巫师前沿站", ["AI前沿"]),
        "books": ("书虫漫步", ["知识卡片", "好书快读"]),
        "tech": ("技术猎手", ["技术干货", "优质译文"]),
    }

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.model_lock = Lock()
        self.runners = {key: FrontierRunner(self.root / key, self.model_lock, channel=key)
                        for key in self.columns}
        self.before = datetime(2026, 12, 4, 6, tzinfo=BEIJING)
        self.due = self.before.replace(hour=7)
        self.url = "https://example.org/essay"
        self.evidence = ["作者在第一项实验的完整记录中比较了不同条件下的结果。",
                         "作者在第二项实验的详细记录中说明了测量方法的限制。"]
        self.source = Source(Candidate("研究笔记", self.url, self.before, True),
                             self.url, "".join(self.evidence), False)
        self.body = ("\n\n".join(self.evidence * 20)
                     + "\n\n[原始研究笔记](" + self.url + ")")

    def run_due(self, runner, passed):
        claims = [{"claim": text, "sourceUrl": self.url, "evidence": text}
                  for text in self.evidence]
        review = {"passed": passed, "issues": [] if passed else ["来源不支持该结论"],
                  "claims": claims, "details": claims}
        draft = {"title": "从两项实验理解记录的边界", "content": self.body}
        responses = [draft, review] if passed else [draft, review, draft, review]
        with patch("frontier_runner.collect_sources", return_value=[self.source]), \
             patch("frontier.model_request", side_effect=responses), \
             patch("frontier_runner.Thread") as worker:
            runner.schedule.tick(self.due)
            runner._run(*worker.call_args.kwargs["args"])
        record, = runner.overview()["runs"]
        return record

    def test_books_selects_aeon_essays_over_video_introductions(self):
        now = datetime.now(timezone.utc)
        essay = Candidate("长文", "https://aeon.co/essays/sample", now, True)
        video = Candidate("短片导读", "https://aeon.co/videos/sample", now, True)
        source = Source(essay, essay.url, "文章正文" * 500, False)
        with patch("frontier.read_feed", return_value=[video, essay]), \
             patch("frontier.read_article", return_value=source) as read:
            self.assertEqual(collect_sources(1, channel="books"), [source])
            read.assert_called_once_with(essay)

    def test_switches_survive_restart_independently(self):
        self.runners["books"].schedule.configure(True, self.before)
        self.runners["tech"].schedule.configure(True, self.before)
        self.runners["books"].schedule.configure(False)
        for key in self.columns:
            runner = FrontierRunner(self.root / key, self.model_lock, channel=key)
            self.assertEqual(runner.schedule.settings()["enabled"], key == "tech")

    def test_rejected_editions_stay_private_after_revision(self):
        for key in ("books", "tech"):
            with self.subTest(key=key):
                runner = self.runners[key]
                runner.schedule.configure(True, self.before)
                runner.publish = lambda *_: self.fail("An unreviewed article was published")
                record = self.run_due(runner, False)
                self.assertEqual(record["stage"], "待人工复核")
                self.assertEqual(record["review"], "needs-review")
                self.assertIsNone(record["url"])
                self.assertIn(self.url, runner.download(record["id"])[1].decode())

    @unittest.skipUnless(shutil.which("hugo"), "requires Hugo")
    def test_scheduled_editions_reach_homepage_rss_and_sitemap(self):
        # Reproduce the explicit posts mount used by the production build.
        site = self.root / "site"
        site.mkdir()
        config = (ROOT / "hugo.toml").read_text()
        (site / "hugo.toml").write_text(config + '\n[[module.mounts]]\n'
                                        'source = "content/posts"\ntarget = "content/posts"\n')
        shutil.copytree(ROOT / "layouts", site / "layouts")
        shutil.copytree(ROOT / "static", site / "static",
                        ignore=shutil.ignore_patterns("upload"))
        initial = self.root / "articles-v1"
        initial.mkdir()
        active = self.root / "active"
        active.symlink_to(initial, target_is_directory=True)

        class LocalTarget:
            revision_id = "initial"

            def revision(self):
                return self.revision_id

            def deploy(target, release, identifier, path, base_revision):
                self.assertEqual(target.revision_id, base_revision)
                for index in ("index.html", "index.xml", "sitemap.xml"):
                    self.assertIn(path, (release / index).read_text())
                page = (release / path.strip("/") / "index.html").read_text()
                self.assertIn(self.url, page)
                self.assertNotIn("待站长审阅", page)
                target.revision_id = "publish-" + identifier
                return {"revision": target.revision_id, "url": ORIGIN + path}

        publisher = Publisher(site, active, LocalTarget(), self.root / "state",
                              hugo_bin=shutil.which("hugo"))
        for key, (name, tags) in self.columns.items():
            with self.subTest(key=key):
                runner = self.runners[key]
                runner.schedule.configure(True, self.before)
                runner.publish = publisher.publish
                runner.receipt = publisher.publication
                record = self.run_due(runner, True)
                self.assertEqual(record["stage"], "已发布", record.get("error"))
                identifier = record["id"]
                self.assertEqual(record["url"], ORIGIN + "/archives/" + identifier + "/")
                metadata, _ = json.JSONDecoder().raw_decode(runner.download(identifier)[1].decode())
                self.assertEqual(metadata["params"]["author"], name)
                published, _ = json.JSONDecoder().raw_decode((active / (identifier + ".md")).read_text())
                self.assertCountEqual(published["tags"], tags)
