"""Per-attempt metrics. No messages, tool arguments, credentials or user identifiers."""

import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from main.llm.providers import OPENAI_RATES
from main.utils.path_utils import get_resources_path

SEARCH_FEE = 0.01
NEWS_INPUT_RESERVE = 128 * 1024


class NewsBudgetExceeded(RuntimeError):
    pass


class UsageStore:
    def __init__(self, path=None):
        self.zone = ZoneInfo(os.getenv("APP_TIMEZONE") or "America/New_York")
        self.path = Path(path or get_resources_path("llm_usage.sqlite3"))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS calls (
                day TEXT, service TEXT, requested TEXT, provider TEXT, model TEXT, status TEXT,
                fallback INTEGER, duration REAL, inputs INTEGER, outputs INTEGER, cached INTEGER, cost REAL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS calls_day ON calls(day)")
            columns = {row[1] for row in db.execute("PRAGMA table_info(calls)")}
            for name, kind in (("searches", "INTEGER"), ("search_cost", "REAL"), ("reserved", "REAL")):
                if name not in columns:
                    db.execute(f"ALTER TABLE calls ADD COLUMN {name} {kind} NOT NULL DEFAULT 0")

    def reserve_news(self, budget, requested, model, fallback, max_output, max_searches):
        # Reserve against the full search context before concurrent groups start paid work.
        # Keep the original billing day even if the response arrives after midnight.
        i, _, o = OPENAI_RATES[model]
        hold = max_searches * SEARCH_FEE + (NEWS_INPUT_RESERVE * i + max_output * o) / 1_000_000
        day = datetime.now(self.zone).date()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            spent = db.execute(
                """SELECT coalesce(sum(coalesce(cost,0) + search_cost + reserved),0)
                   FROM calls WHERE service='stock_news' AND day BETWEEN ? AND ?""",
                (day.replace(day=1).isoformat(), day.isoformat()),
            ).fetchone()[0]
            if spent + hold > budget:
                raise NewsBudgetExceeded("Insufficient monthly news budget")
            return db.execute(
                """INSERT INTO calls(day,service,requested,provider,model,status,fallback,duration,cached,reserved)
                   VALUES (?,'stock_news',?,'openai',?,'pending',?,0,0,?)""",
                (day.isoformat(), requested, model, fallback, hold),
            ).lastrowid

    def record(
        self, service, requested, provider, model, status, fallback, elapsed, result,
        reservation=None, rejected=False,
    ):
        inputs = result.inputs if result else None
        outputs = result.outputs if result else None
        cached = result.cached if result else 0
        searches = result.searches if result else 0
        fees = searches * SEARCH_FEE
        cost = 0.0
        if provider == "openai":
            cost = None
            if inputs is not None and outputs is not None and model in OPENAI_RATES:
                i, c, o = OPENAI_RATES[model]
                cost = ((inputs - cached) * i + cached * c + outputs * o) / 1_000_000
        with closing(sqlite3.connect(self.path)) as db, db:
            if reservation is not None:
                # Keep uncertain charges against this month's limit after a timeout or disconnect.
                db.execute(
                    """UPDATE calls SET status=?, duration=?, inputs=?, outputs=?, cached=?,
                       cost=?, searches=?, search_cost=?, reserved=CASE WHEN ? THEN 0
                       ELSE max(0,reserved-?) END WHERE rowid=?""",
                    (status, elapsed, inputs, outputs, cached, cost, searches, fees,
                     cost is not None or rejected, fees, reservation),
                )
                return
            db.execute(
                """INSERT INTO calls(day,service,requested,provider,model,status,fallback,duration,
                   inputs,outputs,cached,cost,searches,search_cost) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
                    searches,
                    fees,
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
                sum(searches) searches, sum(search_cost) search_cost, sum(reserved) reserved,
                coalesce(sum(cost),0) token_cost, coalesce(sum(cost),0) + sum(search_cost) cost
                FROM calls WHERE day BETWEEN ? AND ?
                GROUP BY day,service,requested,provider,model ORDER BY day DESC,service,model""",
                (first.isoformat(), today.isoformat()),
            ).fetchall()
        return dict(
            start=first.isoformat(),
            end=today.isoformat(),
            timezone=str(self.zone),
            rows=[dict(r) for r in rows],
        )
