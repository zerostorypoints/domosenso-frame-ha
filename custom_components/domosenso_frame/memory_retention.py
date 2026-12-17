"""Bounded, idempotent expiry. Measurement seals and quality counts are independent."""

import asyncio
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timezone
import secrets
import time

from .memory_records import utc_month
from .memory_store import put, setting

DAY = 86_400_000


@dataclass(frozen=True)
class Cutoffs:
    detail: int
    incomplete: int
    diagnostics: int
    month: str


def cutoffs(now_ms):
    now = datetime.fromtimestamp(now_ms / 1000, timezone.utc)

    def shift(n):
        year, month = divmod(now.year * 12 + now.month - 1 - n, 12)
        day = min(now.day, monthrange(year, month + 1)[1])
        return now.replace(year=year, month=month + 1, day=day)

    return Cutoffs(
        *(now_ms - n * DAY for n in (400, 30, 7)),
        shift(35).strftime("%Y-%m"),
    )


@dataclass(frozen=True)
class SweepResult:
    processed: int
    more: bool
    suspended: bool
    checkpoint: int


def pressure(health):
    if health.live_ratio >= 0.95:
        return "pressure"
    return "warning" if health.live_ratio >= 0.80 else "normal"


def clock_ok(db, now_ms, stable_day):
    previous = setting(db, "clock", setting(db, "sweep"))
    if previous is None:
        put(db, "clock", now_ms)
        return True
    elapsed = now_ms - int(previous)
    return elapsed >= 0 and (stable_day or elapsed <= 45 * DAY)


def sweep(db, now_ms, limit=250, *, stable_day=False):
    prev = int(setting(db, "sweep", "0"))
    if not clock_ok(db, now_ms, stable_day):
        return SweepResult(0, False, True, prev)
    c = cutoffs(now_ms)
    n = 0
    rows = db.execute(
        """SELECT id,scope,end,quality FROM observations
        WHERE (quality='complete' AND end<=?) OR (quality='incomplete' AND end<=?)
        ORDER BY end LIMIT ?""",
        (c.detail, c.incomplete, limit),
    ).fetchall()
    for uid, scope, end, quality in rows:
        month = utc_month(end)
        if quality == "complete":
            match = db.execute(
                """UPDATE months SET sealed=1 WHERE scope=? AND month=? AND n>0""",
                (scope, month),
            )
            if not match.rowcount:
                raise ValueError("Missing summary")
        elif quality == "incomplete":
            db.execute(
                """INSERT INTO months(scope,month,expired_bad,updated) VALUES(?,?,1,?)
                ON CONFLICT(scope,month) DO UPDATE SET expired_bad=expired_bad+1""",
                (scope, month, now_ms),
            )
        db.execute("DELETE FROM observations WHERE id=?", (uid,))
        n += 1
    for table, field, expiry in (
        ("diagnostics", "at", c.diagnostics),
        ("months", "month", c.month),
    ):
        if n == limit:
            break
        operator = "<" if table == "months" else "<="
        n += db.execute(
            f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} "
            f"WHERE {field}{operator}? LIMIT ?)",
            (expiry, limit - n),
        ).rowcount
    if n < limit:
        put(db, "clock", now_ms)
        put(db, "sweep", now_ms)
    return SweepResult(n, n == limit, False, now_ms)


async def maintain(runtime):
    while runtime.accepting:
        async with runtime.maintenance_lock:
            if not runtime.accepting:
                return
            now = int(time.time() * 1000)
            if abs(time.time() - time.monotonic() - runtime.wall_origin) > 300:
                runtime.state = "clock_error"
                return
            stable_day = time.monotonic() - runtime.started >= 86400
            outcome = await runtime.executor(
                runtime.store.run,
                True,
                lambda db: sweep(db, now, stable_day=stable_day),
            )
        # A long shutdown delays expiry only. Let the next daily run retry.
        if not outcome.more:
            return
        await asyncio.sleep(0)


def schedule(hass, runtime):
    from homeassistant.core import callback
    from homeassistant.helpers.event import async_call_later

    async def run(_):
        if not runtime.closed:
            try:
                await runtime.maintenance()
            finally:
                if not runtime.closed:
                    plan(86400 - time.time() % 86400 + secrets.randbelow(600))

    @callback
    def plan(delay):
        nonlocal cancel
        cancel = async_call_later(hass, delay, run)

    cancel = None
    plan(0)
    runtime.cancels.append(lambda: cancel())
