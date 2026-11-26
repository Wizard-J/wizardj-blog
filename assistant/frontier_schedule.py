"""Daily Beijing-time Frontier runs, using the same runner as manual generation."""
from datetime import datetime, timedelta
import json
import logging
from threading import RLock, Thread
from time import sleep
from uuid import uuid4
from zoneinfo import ZoneInfo

from publisher import write_json

BEIJING = ZoneInfo("Asia/Shanghai")


def next_run(now):
    at = now.replace(hour=7, minute=0, second=0, microsecond=0)
    return at if now < at else at + timedelta(days=1)


class FrontierSchedule:
    def __init__(self, runner):
        self.runner = runner
        self.path = runner.directory / "schedule.json"
        self.lock = RLock()

    def settings(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"enabled": False, "next": None, "generation": None}

    def configure(self, enabled, now=None):
        with self.lock:
            state = self.settings()
            if state["enabled"] != enabled:
                now = now or datetime.now(BEIJING)
                state = {"enabled": enabled, "next": next_run(now).isoformat() if enabled else None,
                         "generation": str(uuid4())}
                write_json(self.path, state)
            return state

    def tick(self, now):
        with self.lock:
            state = self.settings()
            if not state["enabled"] or datetime.fromisoformat(state["next"]) > now:
                return
            # After downtime, catch up only the latest due edition.
            edition = (next_run(now) - timedelta(days=1)).date().isoformat()
            if not any(run.get("edition") == edition for run in self.runner.records()):
                try:
                    self.runner.start(edition=edition, generation=state["generation"])
                except BlockingIOError:
                    return
            state["next"] = next_run(now).isoformat()
            write_json(self.path, state)

    def serve(self):
        def watch():
            while True:
                try:
                    self.tick(datetime.now(BEIJING))
                except Exception:
                    logging.exception("Frontier scheduler tick failed")
                sleep(15)
        Thread(target=watch, name="frontier-schedule", daemon=True).start()
