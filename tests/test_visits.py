from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assistant"))
from visits import Visits, start_of_range


class VisitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.public = root / "public"
        self.public.mkdir()
        (self.public / "index.html").write_text("<title>博客 &amp; 文章</title>")
        self.visits = Visits(root / "visits.db", self.public)

    def test_page_views_and_dashboard(self):
        for source in ("internal", "external"):
            self.visits.record({"path": "/", "source": source})
        with sqlite3.connect(self.visits.database) as db:
            db.execute("INSERT INTO visits (ts,path,title,source) VALUES (0, '/', 'Old', 'direct')")
        html = self.visits.dashboard(7)
        self.assertIn("<strong>2</strong>", html)
        self.assertIn('博客 &amp; 文章', html)
        self.assertNotIn("Old", html)
        self.assertIn("站内跳转", html)
        self.assertIn("外部链接", html)

    def test_only_published_pages(self):
        for path in ("/assistant/", "/archives/missing/", "/archives/%2e%2e/", "/?secret=1", "//", "/blog.css"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.visits.record({"path": path, "source": "direct"})
        self.assertIn("<strong>0</strong>", self.visits.dashboard(1))

    def test_beijing_day_boundary(self):
        stamp = datetime(2026, 11, 29, 16, 0, tzinfo=timezone.utc)
        self.assertEqual(start_of_range(stamp, 1), int(stamp.timestamp()))

    def test_existing_rows_support_filters_and_zero_filled_trends(self):
        from unittest.mock import patch
        from visits import page_type

        now = datetime(2026, 11, 30, 16, 30, tzinfo=timezone.utc)
        stamp = int(now.timestamp())
        with sqlite3.connect(self.visits.database) as db:
            db.executemany("INSERT INTO visits (ts,path,title,source) VALUES (?,?,?,?)", [
                (stamp - 3600, "/archives/story/", "Earlier", "external"),
                (stamp, "/archives/story/", "Story", "direct"),
                (stamp, "/tags/", "Topics", "internal"),
            ])
        with patch("visits.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            today = self.visits.dashboard(1)
            self.assertIn("<strong>2</strong>", today)
            self.assertIn('<th scope="row">00:00</th><td>2</td>', today)
            self.assertIn("1 次 · 50.0%", today)
            week = self.visits.dashboard(7, "external", "article")
            self.assertIn("<strong>1</strong>", week)
            self.assertIn("Earlier", week)
            self.assertNotIn("Topics", week)
            self.assertIn('<th scope="row">11-30</th><td>1</td>', week)
            self.assertIn('<th scope="row">12-01</th><td>0</td>', week)
            self.assertIn("<strong>0</strong>", self.visits.dashboard(30, "internal", "article"))
        self.assertEqual(page_type("/archives/page/2/"), "list")
        self.assertEqual(page_type("/page/2/"), "list")
        self.assertEqual(page_type("/tags/前沿/"), "tags")

    def test_existing_database_migration_and_minimized_record(self):
        from unittest.mock import Mock
        database = self.public.parent / "old.db"
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE visits(ts INTEGER, path TEXT, title TEXT, source TEXT)")
            db.execute("INSERT INTO visits VALUES (strftime('%s','now'), '/', 'Old', 'direct')")
        visits = Visits(database, self.public)
        visits.region_database = Mock()
        visits.region_database.get.return_value = {"country": {"names": {"zh-CN": "中国"}},
                                                  "subdivisions": [{"names": {"zh-CN": "广东"}}]}
        ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Version/18.0 Mobile/abc Safari/604.1"
        visits.record({"path": "/", "source": "direct", "ip": "1.1.1.1"}, "8.8.8.8", ua)
        with sqlite3.connect(database) as db:
            entry = db.execute("SELECT device,os_family,browser,ip_prefix,region FROM visits ORDER BY rowid DESC").fetchone()
            self.assertEqual(entry, ("手机", "iOS", "Safari", "8.8.8.*", "中国 · 广东"))
        html = visits.dashboard(1)
        self.assertIn("未采集", html)
        self.assertNotIn(ua, html)
        self.assertNotIn("8.8.8.8", html)
        self.assertIn("中国 · 广东", html)
        Visits(database, self.public)

    def test_network_and_device_families(self):
        from visit_client import client_software, network_info
        self.assertEqual(network_info("2606:4700:4700::1111", None)[0], "2606:4700:4700::/48")
        self.assertEqual(network_info("::ffff:8.8.8.8", None)[0], "8.8.8.*")
        self.assertEqual(network_info("8.8.8.8, 9.9.9.9", None)[0], "无法识别")
        self.assertEqual(network_info("127.0.0.1", None)[1], "非公网地址")
        self.assertEqual(client_software("Mozilla (Windows NT) Chrome/130 Edg/130"), ("电脑", "Windows", "Edge"))
        self.assertEqual(client_software("Mozilla (Linux; Android) Chrome/130 Mobile MicroMessenger/8"),
                         ("手机", "Android", "微信"))
