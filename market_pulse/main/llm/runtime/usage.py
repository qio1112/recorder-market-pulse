"""Per-attempt metrics. No messages, tool arguments, credentials or user identifiers."""

import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from main.llm.providers import OPENAI_RATES
from main.utils.path_utils import get_resources_path


class UsageStore:
    def __init__(self, path=None):
        self.zone = ZoneInfo(os.getenv("APP_TIMEZONE") or "America/New_York")
        self.path = Path(path or get_resources_path("llm_usage.sqlite3"))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS calls (
                day TEXT, service TEXT, requested TEXT, provider TEXT, model TEXT, status TEXT,
                fallback INTEGER, duration REAL, inputs INTEGER, outputs INTEGER, cached INTEGER, cost REAL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS calls_day ON calls(day)")

    def record(self, service, requested, provider, model, status, fallback, elapsed, result):
        inputs = result.inputs if result else None
        outputs = result.outputs if result else None
        cached = result.cached if result else 0
        cost = 0.0
        if provider == "openai":
            cost = None
            if inputs is not None and outputs is not None and model in OPENAI_RATES:
                i, c, o = OPENAI_RATES[model]
                cost = ((inputs - cached) * i + cached * c + outputs * o) / 1_000_000
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    datetime.now(self.zone).date().isoformat(),
                    service,
                    requested,
                    provider,
                    model,
                    status,
                    fallback,
                    elapsed,
                    inputs,
                    outputs,
                    cached,
                    cost,
                ),
            )

    def report(self, period):
        today = datetime.now(self.zone).date()
        first = today.replace(day=1) if period == "month" else today - timedelta(days=int(period) - 1)
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT day, service, requested, provider, model,
                count(*) calls, sum(status='error') errors, sum(status='cancelled') cancelled,
                sum(fallback) fallbacks, sum(duration) seconds,
                coalesce(sum(inputs),0) inputs, coalesce(sum(outputs),0) outputs, sum(cached) cached,
                sum(inputs IS NULL OR outputs IS NULL) missing, sum(cost IS NULL) unpriced,
                coalesce(sum(cost),0) cost FROM calls WHERE day BETWEEN ? AND ?
                GROUP BY day,service,requested,provider,model ORDER BY day DESC,service,model""",
                (first.isoformat(), today.isoformat()),
            ).fetchall()
        return dict(
            start=first.isoformat(),
            end=today.isoformat(),
            timezone=str(self.zone),
            rows=[dict(r) for r in rows],
        )
