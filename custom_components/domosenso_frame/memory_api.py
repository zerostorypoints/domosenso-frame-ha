"""Read-only HA session contract, independent of the native grant protocol."""

from dataclasses import dataclass
import secrets
import sqlite3
import time

from .memory_records import DIRECT, month, utc_month
from .memory_retention import DAY, cutoffs, pressure
from .memory_store import setting


@dataclass(frozen=True)
class Grant:
    user: str
    endpoint: str
    refs: tuple
    purpose: str


def observation(row):
    start, end, initial, final, delta = row
    return dict(
        method=DIRECT,
        startUtc=start,
        endUtc=end,
        before=initial,
        after=final,
        delta=delta,
        unit="ppm",
        certainty="observed",
    )


def project(db, grant, now, offset):
    cut = cutoffs(now)
    if grant.purpose == "health":
        sources = []
        for ref in grant.refs:
            n, low, high, bad = db.execute(
                """SELECT count(*), min(end), max(end),
                count(*) FILTER (WHERE quality='incomplete') FROM observations
                WHERE scope=? AND end<=? AND ((quality='complete' AND end>?)
                OR (quality='incomplete' AND end>?))""",
                (ref.scope(DIRECT), now, cut.detail, cut.incomplete),
            ).fetchone()
            sources.append(
                dict(
                    key=ref.key,
                    revision=ref.revision,
                    count=n,
                    oldest=low,
                    newest=high,
                    incomplete=bad,
                )
            )
        return dict(sources=sources, maintenance=int(setting(db, "sweep", 0)))
    scope = grant.refs[0].scope(DIRECT)
    if grant.purpose == "evidence":
        rows = db.execute(
            """SELECT start,end,initial,final,delta,quality,reason FROM observations
             WHERE scope=? AND end<=? AND ((quality='complete' AND end>?) OR
             (quality='incomplete' AND end>?)) ORDER BY end DESC,id DESC LIMIT 26 OFFSET ?""",
            (scope, now, cut.detail, cut.incomplete, offset),
        ).fetchall()
        return dict(
            rows=[
                dict(observation(r[:5]), quality=r[5], reason=r[6]) for r in rows[:25]
            ],
            more=len(rows) > 25,
        )
    row = db.execute(
        """SELECT start,end,initial,final,delta FROM observations WHERE
        scope=? AND quality='complete' AND end>? AND end<=? ORDER BY end DESC LIMIT 1""",
        (scope, cut.detail, now),
    ).fetchone()
    summary = month(db, scope, utc_month(now))
    if summary:
        summary = {
            k: summary[k]
            for k in (
                "utcMonth",
                "count",
                "mean",
                "minimum",
                "maximum",
                "unit",
                "summaryOnly",
            )
        }
    stale = bool(row and row[1] <= now - 90 * DAY)
    return dict(
        version=1,
        state="empty" if not row else "stale" if stale else "ready",
        asOfUtc=now,
        latest=observation(row) if row else None,
        month=summary,
        limitations=["contact_continuity_unverified"],
    )


class Reader:
    def __init__(self, runtime, current, auth=None):
        self.auth = auth
        self.runtime = runtime
        self.current = current
        self.cursors = {}

    async def authorize(self, connection, endpoint, source, purpose):
        user = connection.user
        if self.auth is not None:
            fresh = await self.auth.async_get_user(user.id)
            token_id = getattr(connection, "refresh_token_id", None)
            token = self.auth.async_get_refresh_token(token_id) if token_id else None
            if fresh is not user or token is None or token.user is not user:
                raise ValueError("Session expired")
        runtime = self.runtime
        policy = runtime.policies.get(endpoint)
        if (
            runtime.closed
            or not user.is_active
            or not policy
            or not policy.enabled
            or (
                not user.is_admin
                and (purpose != "snapshot" or user.id not in policy.reader_user_ids)
            )
        ):
            raise ValueError("Denied")
        refs = []
        for binding in policy.sources:
            if purpose != "health" and binding.key != source:
                continue
            if not all(
                user.permissions.check_entity(e, "read")
                for e in (binding.window, binding.co2)
            ):
                raise ValueError("Denied")
            ref = runtime.refs.get(binding.key)
            if ref is not None and self.current(binding):
                refs.append(ref)
            elif purpose != "health":
                raise ValueError("Denied")
        if purpose != "health" and len(refs) != 1:
            raise ValueError("Denied")
        return Grant(user.id, endpoint, tuple(refs), purpose)

    async def window(self, connection, msg):
        """Resolve the card's existing pair without granting endpoint discovery."""
        matches = {
            (endpoint, b.key)
            for endpoint, policy in self.runtime.policies.items()
            if policy.enabled
            and (
                connection.user.is_admin or connection.user.id in policy.reader_user_ids
            )
            for b in policy.sources
            if (b.co2, b.window) == (msg["co2"], msg["window"])
        }
        if not matches:
            raise ValueError("Unknown pair")
        # normalize() requires identical bindings for a pair across endpoints.
        endpoint, key = min(matches)
        grant = await self.authorize(connection, endpoint, key, "snapshot")
        now = int(time.time() * 1000)
        scope = grant.refs[0].scope(DIRECT)

        def read(db):
            return db.execute(
                """SELECT count(*),avg(delta) FROM observations
                WHERE scope=? AND quality='complete' AND end>? AND end<=?""",
                (scope, now - 30 * DAY, now),
            ).fetchone()

        count, mean = await self.runtime.read(read)
        if (
            grant != await self.authorize(connection, endpoint, key, "snapshot")
            or not self.runtime.accepting
        ):
            raise ValueError("Revoked")
        return dict(count=count, mean=round(mean) if count else None)

    async def request(self, connection, msg, purpose):
        if purpose == "window":
            return await self.window(connection, msg)
        rt = self.runtime
        endpoint, source = msg["endpoint"], msg.get("source")
        record = self.cursors.pop(msg["cursor"], None) if msg.get("cursor") else None
        grant = await self.authorize(connection, endpoint, source, purpose)
        now = int(time.time() * 1000)
        offset = 0
        if msg.get("cursor"):
            if not record or record[0] != grant or record[1] <= now:
                raise ValueError("Invalid cursor")
            offset = record[2]
        if not rt.accepting and purpose == "health":
            return dict(
                state=rt.state if not rt.paused else "paused", sources=[], version=1
            )
        if not rt.accepting and purpose == "snapshot":
            return dict(
                version=1,
                state="unavailable",
                asOfUtc=now,
                latest=None,
                month=None,
                limitations=[],
            )
        response = await rt.read(lambda db: project(db, grant, now, offset))
        if purpose == "health":
            health = await rt.executor(rt.store.health)
            response.update(
                version=1,
                state=rt.state,
                size=health.size,
                freePages=health.free_pages,
                schema=health.schema,
                capacity=pressure(health),
                gaps=rt.gaps,
            )
        if (
            not rt.accepting
            or await self.authorize(connection, endpoint, source, purpose) != grant
        ):
            raise ValueError("Revoked")
        if purpose == "evidence":
            token = None
            if response.pop("more"):
                token = secrets.token_urlsafe(24)
                if len(self.cursors) >= 128:
                    self.cursors.pop(next(iter(self.cursors)))
                self.cursors[token] = (grant, now + 300000, offset + 25)
            response.update(version=1, cursor=token)
        return response


def register(hass, runtime, register_command):
    import voluptuous as vol
    from homeassistant.components import websocket_api
    from .memory_contact import identity

    reader = Reader(
        runtime, lambda b: runtime.identities.get(b.key) == identity(hass, b), hass.auth
    )

    def command(purpose):
        schema = {
            vol.Required("type"): "domosenso_frame/home_memory_" + purpose,
            vol.Required("version"): 1,
        }
        if purpose == "window":
            schema.update({vol.Required("co2"): str, vol.Required("window"): str})
        else:
            schema[vol.Required("endpoint")] = str
        if purpose in ("snapshot", "evidence"):
            schema[vol.Required("source")] = str
        if purpose == "evidence":
            schema[vol.Optional("cursor")] = str

        @websocket_api.websocket_command(schema)
        @websocket_api.async_response
        async def handle(_hass, connection, msg):
            try:
                result = await reader.request(connection, msg, purpose)
                connection.send_result(msg["id"], result)
            except (ValueError, KeyError, OSError, sqlite3.Error):
                connection.send_error(msg["id"], "frame_denied", "Memory unavailable")

        register_command(hass, handle)

    for purpose in ("snapshot", "health", "evidence", "window"):
        command(purpose)
