"""Evaluate a scoped lamp with direct, recent evidence and no actuator access."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from .home_status_insights import bounded_value, fresh_state

UNLIT_REASON = 'recent_unlit_lux'
EMPTY_REASON = 'room_empty'
REASONS = (UNLIT_REASON, EMPTY_REASON)
DECISIONS = ('show', 'skip')
DEFAULT_LUX_THRESHOLD = 200
MAX_LUX = 200_000
OFF_SETTLE = timedelta(minutes=1)
UNLIT_AGE = timedelta(minutes=15)
MIN_EMPTY = timedelta(minutes=15)
PRESENCE_AGE = timedelta(minutes=30)
JOB_TTL = timedelta(minutes=2)
REVIEW_INTERVAL = timedelta(minutes=5)
MAX_SCOPES = 64


def changed_at(state, now):
    at = getattr(state, 'last_changed', None)
    return at if isinstance(at, datetime) and at.tzinfo is not None and at <= now else None


def minutes(value):
    return min(1440, int(value.total_seconds() // 60))


@dataclass(frozen=True)
class Unlit:
    value: float
    at: datetime


@dataclass(frozen=True)
class LightingInputs:
    lamp_on: bool | None
    on_since: datetime | None
    presence: str
    empty_since: datetime | None
    unlit: Unlit | None
    reasons: tuple

    @property
    def signature(self):
        return self.on_since, self.reasons

    def facts(self, now):
        return {
            'lampOnMinutes': minutes(now - self.on_since),
            'emptyMinutes': minutes(now - self.empty_since) if self.empty_since else None,
            'unlitLux': self.unlit.value if self.unlit else None,
            'unlitAgeMinutes': minutes(now - self.unlit.at) if self.unlit else None,
        }


@dataclass(frozen=True)
class LightingJob:
    binding: object
    expires: datetime
    signature: tuple
    payload: dict


@dataclass(frozen=True)
class LightingDecision:
    binding: object
    at: datetime
    signature: tuple
    reason: str | None


class LightingAdvisor:
    def __init__(self, config, get_state):
        self.config = config
        self.get_state = get_state
        self.unlit = None
        self.pending = {}
        self.decisions = []

    def lamp(self, now):
        state = self.get_state(self.config['light'])
        if not state or state.state not in ('on', 'off') or state.attributes.get('restored'):
            return None, None
        at = changed_at(state, now)
        return (state.state == 'on', at) if at is not None else (None, None)

    def observe(self, now):
        """Capture a measurement only when the selected lamp was known off at the report."""
        lamp_on, off_at = self.lamp(now)
        if lamp_on is not False or now < off_at + OFF_SETTLE:
            return
        state = fresh_state(self.config['illuminance'], now, self.get_state, lambda _: True, UNLIT_AGE)
        if (not state or state.last_reported < off_at + OFF_SETTLE
                or (self.unlit and state.last_reported <= self.unlit.at)):
            return
        value = bounded_value(state.state, 0, MAX_LUX, text=True)
        if state.attributes.get('unit_of_measurement') == 'lx' and value is not None:
            self.unlit = Unlit(value, state.last_reported)

    def inputs(self, now, can_read):
        if not can_read(self.config['light']):
            return None
        lamp_on, lamp_since = self.lamp(now)
        presence = fresh_state(self.config.get('presence'), now, self.get_state, can_read, PRESENCE_AGE)
        presence_at = changed_at(presence, now)
        occupied = 'unknown'
        if (presence_at is not None and presence_at <= presence.last_reported
                and presence.attributes.get('device_class') in ('presence', 'occupancy')):
            occupied = {'on': 'occupied', 'off': 'empty'}.get(presence.state, 'unknown')
        empty_since = presence_at if occupied == 'empty' else None
        unlit = (self.unlit if self.unlit and timedelta(0) <= now - self.unlit.at <= UNLIT_AGE
                 and can_read(self.config['illuminance']) else None)
        reasons = []
        if lamp_on and unlit and unlit.value >= self.config.get('lux_threshold', DEFAULT_LUX_THRESHOLD):
            reasons.append(UNLIT_REASON)
        if lamp_on and empty_since is not None and now - empty_since >= MIN_EMPTY:
            reasons.append(EMPTY_REASON)
        return LightingInputs(lamp_on, lamp_since if lamp_on else None, occupied, empty_since, unlit, tuple(reasons))

    def snapshot(self, now, binding, current):
        if current is None:
            return None
        return {
            'label': self.config['label'], 'lampOn': current.lamp_on, 'presence': current.presence,
            'unlitLux': current.unlit.value if current.unlit else None,
            'recommendation': self.recommendation(now, binding, current),
        }

    def prune(self, now):
        for owner, pending in tuple(self.pending.items()):
            if now >= pending.expires:
                self.forget(owner)
        self.decisions = [entry for entry in self.decisions if now < entry.at + REVIEW_INTERVAL]

    def forget(self, owner):
        self.pending.pop(owner, None)

    def job(self, now, owner, binding, current):
        self.prune(now)
        pending = self.pending.get(owner)
        if binding is None or not current or not current.reasons:
            self.forget(owner)
            return None
        if pending and pending.binding == binding and pending.signature == current.signature:
            return pending.payload
        self.forget(owner)
        if any(entry.binding == binding and entry.signature == current.signature for entry in self.decisions):
            return None
        if any(entry.binding == binding for entry in self.pending.values()) or len(self.pending) >= MAX_SCOPES:
            return None
        payload = {'id': uuid4().hex, 'facts': current.facts(now), 'reasons': list(current.reasons)}
        self.pending[owner] = LightingJob(binding, now + JOB_TTL, current.signature, payload)
        return payload

    def submit(self, now, owner, binding, current, job_id, decision, reason):
        self.prune(now)
        pending = self.pending.get(owner)
        if (binding is None or pending is None or pending.binding != binding or pending.payload['id'] != job_id
                or not current or not current.reasons or current.signature != pending.signature):
            raise ValueError('Lighting advice no longer current')
        if (decision not in DECISIONS or (decision == 'show' and reason is None)
                or (reason is not None and reason not in current.reasons)):
            raise ValueError('Unsupported lighting advice')
        self.forget(owner)
        retained = [entry for entry in self.decisions if entry.binding != binding]
        self.decisions = retained[-(MAX_SCOPES - 1):]
        self.decisions.append(LightingDecision(binding, now, current.signature, reason if decision == 'show' else None))

    def recommendation(self, now, binding, current):
        if binding is None:
            return None
        for entry in self.decisions:
            if (entry.binding == binding and entry.signature[0] == current.on_since
                    and entry.reason in current.reasons and entry.at <= now < entry.at + REVIEW_INTERVAL):
                return {'at': entry.at.isoformat(), 'reason': entry.reason}
        return None
