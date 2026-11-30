"""First-party page views for published Hugo pages."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import escape, unescape
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote, unquote

BEIJING = timezone(timedelta(hours=8))
SOURCES = {"direct": "直接或未知", "internal": "站内跳转", "external": "外部链接"}
SECTIONS = {"about", "archives", "tags", "categories", "page", "pages", "posts"}
RANGES = {1: "今天", 7: "近 7 天", 30: "近 30 天"}


def start_of_range(now, days):
    midnight = now.astimezone(BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((midnight - timedelta(days=days - 1)).timestamp())


class Visits:
    def __init__(self, database, public_root):
        self.database = database
        self.public_root = Path(public_root)
        with closing(sqlite3.connect(database)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS visits (
                    ts INTEGER NOT NULL, path TEXT NOT NULL, title TEXT NOT NULL, source TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS visits_time ON visits(ts);
            """)

    def record(self, payload):
        raw, source = payload.get("path"), payload.get("source")
        if not isinstance(raw, str) or len(raw) > 2048 or not isinstance(source, str) or source not in SOURCES:
            raise ValueError
        path = unquote(raw, errors="strict")
        if (not path.startswith("/") or not path.endswith("/") or any(ord(c) < 32 for c in path)
                or any(c in path for c in ("?", "#", "\\", "%", "//", "\x7f"))):
            raise ValueError
        parts = path.strip("/").split("/") if path != "/" else []
        if parts and (parts[0] not in SECTIONS or any(p.startswith(".") for p in parts)):
            raise ValueError
        root = self.public_root.resolve()
        page = root.joinpath(*parts, "index.html").resolve()
        if not page.is_relative_to(root) or not page.is_file():
            raise ValueError
        with page.open(encoding="utf-8") as html:
            head = html.read(4096)
        title = re.search(r"<title>(.*?)</title>", head, re.S | re.I)
        label = unescape(title.group(1)).strip().rsplit(" · ", 1)[0] if title else path
        now = datetime.now(BEIJING)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DELETE FROM visits WHERE ts < ?", (start_of_range(now, 30),))
            db.execute("INSERT INTO visits VALUES (?,?,?,?)", (int(now.timestamp()), path, label[:256], source))

    def dashboard(self, days):
        now = datetime.now(BEIJING)
        since = (start_of_range(now, days),)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DELETE FROM visits WHERE ts < ?", (start_of_range(now, 30),))
            total = db.execute("SELECT COUNT(*) FROM visits WHERE ts>=?", since).fetchone()[0]
            popular = db.execute("""SELECT path,title,COUNT(*) AS views,MAX(rowid) FROM visits
                                    WHERE ts>=? GROUP BY path ORDER BY views DESC,path LIMIT 10""", since).fetchall()
            recent = db.execute("""SELECT path,title,ts,source FROM visits WHERE ts>=?
                                   ORDER BY ts DESC,rowid DESC LIMIT 50""", since).fetchall()
        def link(path, title):
            return f'<a href="{quote(path)}">{escape(title)}</a>'
        ranks = "".join(f"<li>{link(p,t)} <b>{n} 次</b></li>" for p,t,n,_ in popular)
        rows = []
        for p,t,stamp,source in recent:
            clock = datetime.fromtimestamp(stamp, BEIJING).strftime("%m-%d %H:%M:%S")
            rows.append(f"<tr><td>{clock}</td><td>{link(p,t)}</td><td>{SOURCES[source]}</td></tr>")
        filters = " ".join(f'<a href="?days={n}" aria-current="{str(n == days).lower()}">{label}</a>'
                           for n,label in RANGES.items())
        template = Path(__file__).with_name("visits.html").read_text(encoding="utf-8")
        values = {"filters": filters, "total": str(total), "popular": ranks, "rows": "".join(rows),
                  "empty": "" if total else "<p>这段时间还没有访问记录。</p>"}
        return template.format_map(values)
