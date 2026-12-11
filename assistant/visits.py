"""First-party page views for published Hugo pages."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import escape, unescape
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote, unquote

from visit_client import client_software, network_info, open_region_database

BEIJING = timezone(timedelta(hours=8))
SOURCES = {"direct": "直接或未知", "internal": "站内跳转", "external": "外部链接"}
SECTIONS = {"about", "archives", "tags", "categories", "page", "pages", "posts"}
PAGE_TYPES = {"home": "首页", "list": "文章列表", "article": "文章详情", "tags": "标签",
              "categories": "分类", "about": "关于", "other": "其他页面"}
RANGES = {1: "今天", 7: "近 7 天", 30: "近 30 天"}


def start_of_range(now, days):
    midnight = now.astimezone(BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((midnight - timedelta(days=days - 1)).timestamp())


def page_type(path):
    if path == "/":
        return "home"
    parts = path.strip("/").split("/")
    section = parts[0]
    if section in ("about", "tags", "categories"):
        return section
    if section == "page":
        return "list"
    if section in ("archives", "posts"):
        return "article" if len(parts) == 2 and parts[1] != "page" else "list"
    return "other"


def choice_options(labels, selected):
    return "".join(f'<option value="{key}"{" selected" if key == selected else ""}>{label}</option>'
                   for key, label in labels.items())


def breakdown(labels, counts, total):
    items = []
    for key, count in sorted(counts.items(), key=lambda pair: -pair[1]):
        percent = count / total * 100
        items.append(f'<li><span>{labels[key]}</span><span>{count} 次 · {percent:.1f}%</span></li>')
    return "".join(items) or '<li class="muted">暂无记录</li>'


def trend_html(buckets, since, step, last):
    points = [(datetime.fromtimestamp(ts, BEIJING).strftime("%H:00" if step == 3600 else "%m-%d"),
               buckets.get((ts - since) // step, 0)) for ts in range(since, last + 1, step)]
    peak_label, peak_count = max(points, key=lambda point: point[1])
    peak = max(1, peak_count)
    annotation = f'<span class="peak">峰值 {peak_label} · {peak_count} 次</span>' if peak_count else ""
    width = 600 / len(points)
    bars, rows = [], []
    for index, (label, count) in enumerate(points):
        height = 84 * count / peak
        bars.append(f'<rect x="{index * width + width * .12:.2f}" y="{84-height:.2f}" '
                    f'width="{width * .76:.2f}" height="{height:.2f}"><title>{label} · {count} 次</title></rect>')
        rows.append(f'<tr><th scope="row">{label}</th><td>{count}</td></tr>')
    tick_count = min(5, len(points))
    tick_indices = [round(index * (len(points) - 1) / max(1, tick_count - 1)) for index in range(tick_count)]
    ticks = "".join(f"<span>{points[index][0]}</span>" for index in tick_indices)
    return (f'{annotation}<svg viewBox="0 0 600 85" preserveAspectRatio="none" aria-hidden="true">{"".join(bars)}</svg>'
            f'<div class="axis" aria-hidden="true">{ticks}</div>'
            '<details><summary>查看趋势明细</summary><table><thead><tr><th>时段</th><th>浏览次数</th></tr>'
            f'</thead><tbody>{"".join(rows)}</tbody></table></details>')


class Visits:
    def __init__(self, database, public_root):
        self.region_database = open_region_database()
        self.database = database
        self.public_root = Path(public_root)
        with closing(sqlite3.connect(database)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS visits (
                    ts INTEGER NOT NULL, path TEXT NOT NULL, title TEXT NOT NULL, source TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS visits_time ON visits(ts);
            """)

            with db:
                db.execute("BEGIN IMMEDIATE")
                columns = {row[1] for row in db.execute("PRAGMA table_info(visits)")}
                for column in ("device", "os_family", "browser", "ip_prefix", "region"):
                    if column not in columns:
                        db.execute(f"ALTER TABLE visits ADD COLUMN {column} TEXT")

    def record(self, payload, peer="", user_agent=""):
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
        device, system, browser = client_software(user_agent)
        prefix, region = network_info(peer, self.region_database)
        now = datetime.now(BEIJING)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DELETE FROM visits WHERE ts < ?", (start_of_range(now, 30),))
            db.execute("""INSERT INTO visits (ts,path,title,source,device,os_family,browser,ip_prefix,region)
                          VALUES (?,?,?,?,?,?,?,?,?)""",
                       (int(now.timestamp()), path, label[:256], source, device, system, browser, prefix, region))

    def dashboard(self, days, source="", kind=""):
        now = datetime.now(BEIJING)
        since = start_of_range(now, days)
        step = 3600 if days == 1 else 86400
        where = "ts >= ? AND ts <= ?"
        params = [since, int(now.timestamp())]
        if source in SOURCES:
            where += " AND source = ?"
            params.append(source)
        if kind in PAGE_TYPES:
            where += " AND page_type(path) = ?"
            params.append(kind)

        with closing(sqlite3.connect(self.database)) as db, db:
            db.create_function("page_type", 1, page_type, deterministic=True)
            db.execute("DELETE FROM visits WHERE ts < ?", (start_of_range(now, 30),))
            total, pages = db.execute(f"SELECT count(*),count(DISTINCT path) FROM visits WHERE {where}",
                                      params).fetchone()
            by_source = dict(db.execute(f"SELECT source,count(*) FROM visits WHERE {where} GROUP BY source", params))
            by_type = dict(db.execute(f"SELECT page_type(path),count(*) FROM visits WHERE {where} GROUP BY 1", params))
            by_device = dict(db.execute(f"""SELECT COALESCE(device,'未采集'), COUNT(*) FROM visits
                                           WHERE {where} GROUP BY 1""", params))
            buckets = dict(db.execute(f"SELECT (ts-?)/?,count(*) FROM visits WHERE {where} GROUP BY 1",
                                      [since, step, *params]))
            popular = db.execute(f"""SELECT path,title,COUNT(*) AS views,MAX(rowid) FROM visits
                                    WHERE {where} GROUP BY path ORDER BY views DESC,path LIMIT 10""", params).fetchall()
            recent = db.execute(f"""SELECT path,title,ts,source,device,os_family,browser,ip_prefix,region FROM visits WHERE {where}
                                   ORDER BY ts DESC,rowid DESC LIMIT 50""", params).fetchall()

        def link(path, title):
            return f'<a href="{quote(path)}">{escape(title)}</a>'

        ranks = "".join(f"<li>{link(path, title)} <b>{count} 次</b></li>" for path, title, count, _ in popular)
        rows = []
        for path, title, stamp, origin, device, system, browser, prefix, region in recent:
            clock = datetime.fromtimestamp(stamp, BEIJING).strftime("%m-%d %H:%M:%S")
            client = " · ".join([device, system, browser]) if device else "未采集"
            rows.append(f"<tr><td>{clock}</td><td>{link(path, title)}</td><td data-label='来源'>{SOURCES[origin]}</td>"
                        f"<td data-label='设备'>{escape(client)}</td><td data-label='脱敏 IP'>{escape(prefix or '未采集')}</td>"
                        f"<td data-label='地区'>{escape(region or '未采集')}</td></tr>")
        values = {
            "periods": choice_options(RANGES, days),
            "sources": choice_options({"": "全部来源", **SOURCES}, source),
            "types": choice_options({"": "全部页面", **PAGE_TYPES}, kind),
            "total": str(total), "pages": str(pages),
            "by_source": breakdown(SOURCES, by_source, total),
            "by_device": breakdown({key: escape(key) for key in by_device}, by_device, total),
            "by_type": breakdown(PAGE_TYPES, by_type, total),
            "granularity": "分时" if days == 1 else "逐日",
            "trend": trend_html(buckets, since, step, int(now.timestamp())),
            "popular": ranks, "rows": "".join(rows),
            "empty": "" if total else "<p>当前条件下没有已记录的访问。</p>",
        }
        return Path(__file__).with_name("visits.html").read_text(encoding="utf-8").format_map(values)
