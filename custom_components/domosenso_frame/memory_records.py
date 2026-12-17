"""Immutable source revisions and one-transaction monthly evidence."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math

DIRECT = "contact_co2_15m_v1"


def fingerprint(value):
    return sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def utc_month(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m")


@dataclass(frozen=True)
class SourceRef:
    key: str
    revision: int
    identity: str

    def scope(self, method):
        return f"{self.key}:{self.revision}:{method}"


def retire(db, key, now_ms):
    db.execute("UPDATE sources SET active=0 WHERE key=? AND active=1", (key,))


def resolve_source(db, binding, identity, now_ms):
    key = binding.key
    sig = fingerprint((identity, binding.closed, binding.open, "ppm"))
    rows = db.execute(
        "SELECT key,revision,identity,active FROM sources WHERE key=? OR identity=?",
        (key, sig),
    ).fetchall()
    revision = 1
    for other, rev, previous, active in rows:
        if other != key:
            if active:
                raise ValueError("Alias")
            continue
        if previous == sig and active:
            return SourceRef(key, rev, sig)
        revision = max(revision, rev + 1)
    retire(db, key, now_ms)
    db.execute("INSERT INTO sources VALUES(?,?,?,1)", (key, revision, sig))
    return SourceRef(key, revision, sig)


@dataclass(frozen=True)
class Observation:
    ref: SourceRef
    start: int
    end: int | None = None
    initial: float | None = None
    final: float | None = None
    quality: str = "pending"
    reason: str = ""
    method: str = DIRECT

    @property
    def delta(self):
        return self.final - self.initial if self.quality == "complete" else None

    @property
    def scope(self):
        return self.ref.scope(self.method)


def month(db, scope, utc_month):
    row = db.execute(
        """SELECT n,total,low,high,negative,positive,sealed,expired_bad FROM months
                        WHERE scope=? AND month=?""",
        (scope, utc_month),
    ).fetchone()
    if not row:
        return None
    n, total, lo, hi, neg, pos, sealed, bad = row
    return dict(
        utcMonth=utc_month,
        count=n,
        mean=total / n if n else None,
        minimum=lo,
        maximum=hi,
        unit="ppm",
        negative=neg,
        positive=pos,
        summaryOnly=bool(sealed),
        expiredBad=bad,
    )


def apply(db, record):
    ref, scope = record.ref, record.scope
    if record.method != DIRECT:
        raise ValueError("Unknown method")
    if not db.execute(
        "SELECT 1 FROM sources WHERE key=? AND revision=? AND identity=? AND active",
        (ref.key, ref.revision, ref.identity),
    ).fetchone():
        raise ValueError("Stale revision")
    if record.quality not in ("pending", "complete", "incomplete"):
        raise ValueError("Invalid quality")
    if (record.end is None) != (record.quality == "pending") or (
        record.end is not None and record.end < record.start
    ):
        raise ValueError("Invalid interval")
    for value in (record.initial, record.final):
        if value is not None and (
            type(value) not in (float, int)
            or not math.isfinite(value)
            or not 0 <= value <= 100000
        ):
            raise ValueError("Invalid ppm")
    if record.reason not in (
        "",
        "baseline",
        "closed",
        "unknown",
        "timeout",
        "gap",
        "interrupted",
        "revision",
        "incomplete",
    ):
        raise ValueError("Invalid reason")
    delta = None
    if record.quality == "complete":
        if record.initial is None or record.final is None:
            raise ValueError("Missing ppm")
        delta = record.final - record.initial
    installation = db.execute("SELECT installation FROM meta").fetchone()[0]
    uid = fingerprint((installation, scope, record.start))
    row = db.execute(
        "SELECT quality,end,initial,final,reason FROM observations WHERE id=?", (uid,)
    ).fetchone()
    if row:
        if row == (
            record.quality,
            record.end,
            record.initial,
            record.final,
            record.reason,
        ):
            return "duplicate"
        if row[0] != "pending" or record.quality == "pending":
            raise ValueError("Terminal observation is immutable")
    stamp = record.start if record.end is None else record.end
    period = utc_month(stamp)
    if db.execute(
        "SELECT 1 FROM months WHERE scope=? AND month=? AND sealed", (scope, period)
    ).fetchone():
        raise ValueError("Sealed month")
    db.execute(
        """INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET end=excluded.end, quality=excluded.quality, reason=excluded.reason,
        initial=excluded.initial, final=excluded.final, delta=excluded.delta""",
        (
            uid,
            record.method,
            scope,
            record.start,
            record.end,
            record.quality,
            record.reason,
            record.initial,
            record.final,
            delta,
            '{"v":1}',
        ),
    )
    if delta is not None:
        db.execute(
            """INSERT INTO months(scope,month,n,total,low,high,negative,positive,updated)
            VALUES(?,?,1,?,?,?,?,?,?) ON CONFLICT(scope,month) DO UPDATE SET
            n=n+1,total=total+excluded.total,low=min(coalesce(low,excluded.low),excluded.low),
            high=max(coalesce(high,excluded.high),excluded.high),negative=negative+excluded.negative,
            positive=positive+excluded.positive,updated=max(updated,excluded.updated)""",
            (scope, period, delta, delta, delta, delta < 0, delta > 0, stamp),
        )
    return "finalized" if row else record.quality
