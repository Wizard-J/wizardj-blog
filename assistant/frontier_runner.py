"""Manually run Wizard Frontier and keep the resulting draft private."""

import fcntl
import json
import os
import stat
import tempfile
from datetime import datetime
from pathlib import Path
from threading import Thread
from uuid import UUID, uuid4
import logging

from frontier_schedule import BEIJING, FrontierSchedule
from publisher import PublishError
from remote_publish import RemotePublishError
from frontier import CHANNELS, collect_sources, generate_article, review_article, revise_article, write_draft
from model_client import ModelError, route_notice
from state import require_private


INTERRUPTED = "上次试跑中断，请重新发起。"


class FrontierRunner:
    def __init__(self, directory, model_lock, channel="frontier"):
        if channel not in CHANNELS:
            raise ValueError("无效的栏目")
        self.channel = channel
        self.directory = Path(directory).expanduser().absolute()
        if self.directory.is_symlink() or {"content", "public", "static", "releases"}.intersection(
            self.directory.resolve().parts
        ):
            raise ValueError("前沿站草稿目录必须位于发布目录之外")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        require_private(self.directory.lstat(), stat.S_ISDIR, "Frontier draft directory")
        self.model_lock = model_lock
        self.schedule = FrontierSchedule(self)
        self.publish = None
        self.receipt = lambda identifier: None

    def _lock(self):
        descriptor = os.open(self.directory / ".run.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            require_private(os.fstat(descriptor), stat.S_ISREG, "Frontier run lock")
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    def _state_path(self, identifier):
        if not isinstance(identifier, str) or str(UUID(identifier, version=4)) != identifier:
            raise ValueError("试跑编号无效")
        return self.directory / (identifier + ".json")

    def _save_state(self, state):
        destination = self._state_path(state["id"])
        fd, temp_path = tempfile.mkstemp(prefix=".run-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(state, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, destination)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    @staticmethod
    def _read_private(path):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            require_private(os.fstat(stream.fileno()), stat.S_ISREG, "Frontier output")
            return stream.read()

    def _read_state(self, identifier):
        try:
            return json.loads(self._read_private(self._state_path(identifier)))
        except FileNotFoundError:
            return None

    def _filename(self, identifier):
        self._state_path(identifier)
        return f"wizard-{self.channel}-{identifier}.md"

    def records(self):
        paths = sorted(self.directory.glob("????????-????-????-????-????????????.json"),
                       key=lambda path: path.stat().st_mtime_ns, reverse=True)
        return [self._read_state(path.stem) for path in paths]

    def overview(self):
        rows = []
        for run in self.records()[:12]:
            run = self.status(run["id"])
            published = self.receipt(run["id"])
            rows.append({**run, "url": published["url"] if published else None})
        settings = self.schedule.settings()
        return {"enabled": settings["enabled"], "next": settings["next"], "runs": rows,
                "can_publish": self.publish is not None}

    def start(self, *, edition=None, generation=None):
        try:
            lock = self._lock()
        except BlockingIOError:
            raise BlockingIOError(f"{CHANNELS[self.channel].name}已有任务正在运行") from None
        if not self.model_lock.acquire(blocking=False):
            os.close(lock)
            raise BlockingIOError("助手正在使用模型，请稍后再试")
        now = datetime.now(BEIJING)
        state = {"id": str(uuid4()), "status": "running", "stage": "采集来源",
                 "started": now.isoformat(timespec="seconds"), "edition": edition}
        try:
            self._save_state(state)
            Thread(target=self._run, args=(state.copy(), lock, generation), daemon=True).start()
        except BaseException:
            self.model_lock.release()
            os.close(lock)
            raise
        return state

    def _run(self, state, lock, generation):
        identifier = state["id"]
        route_token = route_notice.set(lambda label: state.setdefault("model_routes", {}).update({state["stage"]: label}))
        draft_ready = False
        try:
            excluded = set()
            for previous in self.records():
                if previous.get("sources") and self.receipt(previous["id"]):
                    excluded.update(previous["sources"])
            sources = collect_sources(1 if self.channel == "books" else 4, excluded, self.channel)
            now = datetime.now(BEIJING)
            state.update(stage="生成文章", source_count=len(sources))
            self._save_state(state)
            title, content = generate_article(sources, now, self.channel)
            state.update(stage="核验来源", title=title)
            self._save_state(state)
            issues = review_article(title, content, sources, self.channel)
            if issues and generation and not any("审核不可用" in issue for issue in issues):
                state.update(stage="按核验意见修订", issues=issues)
                self._save_state(state)
                try:
                    revised_title, revised_body = revise_article(title, content, sources, issues, self.channel)
                    issues = review_article(revised_title, revised_body, sources, self.channel)
                    title, content = revised_title, revised_body
                except (ValueError, ModelError, OSError):
                    issues = [*issues, "本次修订未完成，已保留原稿"]
            state.update(title=title, review="needs-review" if issues else "passed", issues=issues,
                         sources=[s.candidate.url for s in sources if s.candidate.url in content])
            with tempfile.TemporaryDirectory(prefix=".draft-", dir=self.directory) as staging:
                draft = Path(staging) / "draft.md"
                write_draft(draft, title, content, sources, issues, now, self.channel, state["edition"])
                with draft.open("rb") as article:
                    os.fsync(article.fileno())
                os.link(draft, self.directory / self._filename(identifier))
            draft_ready = True
            state.update(stage="待人工复核" if issues else "待发布")
            self._save_state(state)
            if generation and not issues:
                with self.schedule.lock:
                    settings = self.schedule.settings()
                    if settings["enabled"] and settings["generation"] == generation:
                        if self.publish is None:
                            raise PublishError("发布服务未配置")
                        state.update(stage="正在发布")
                        self._save_state(state)
                        self.publish(identifier, self._read_private(self.directory / self._filename(identifier)))
                        state.update(stage="已发布")
            state.update(status="done")
        except (ModelError, ValueError, PublishError, RemotePublishError) as error:
            state.update(status="done" if draft_ready else "failed", error=str(error))
        except Exception:
            logging.exception("Frontier run failed at %s", state["stage"])
            state.update(status="done" if draft_ready else "failed", error="任务中断，请查看服务日志。")
        finally:
            try:
                route_notice.reset(route_token)
                state["finished"] = datetime.now(BEIJING).isoformat(timespec="seconds")
                self._save_state(state)
            finally:
                self.model_lock.release()
                os.close(lock)

    def status(self, identifier):
        state = self._read_state(identifier)
        if not state or state["status"] != "running":
            return state
        try:
            lock = self._lock()
        except BlockingIOError:
            return state
        try:
            state = self._read_state(identifier)
            if state["status"] == "running":
                try:
                    data = self._read_private(self.directory / self._filename(identifier))
                    meta, _ = json.JSONDecoder().raw_decode(data.decode("utf-8"))
                    if meta["draft"] is not True:
                        raise ValueError
                    state = {
                        **state, "status": "done", "stage": "任务中断，草稿已恢复", "title": meta["title"],
                        "review": meta["params"]["review"],
                    }
                except (OSError, ValueError, KeyError):
                    state.update(status="failed", error=INTERRUPTED)
                self._save_state(state)
            return state
        finally:
            os.close(lock)

    def download(self, identifier):
        state = self.status(identifier)
        if not state or state["status"] != "done":
            raise ValueError("试跑还没有可下载的草稿")
        filename = self._filename(identifier)
        try:
            return filename, self._read_private(self.directory / filename)
        except (OSError, ValueError):
            raise ValueError("未能读取私有草稿") from None
