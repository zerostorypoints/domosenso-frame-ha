"""Bounded ventilation assessments for an opted-in Home Status endpoint."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from .co2_shadow import DECISIONS
from .home_status import JOB_TTL, supported_reasons
from .home_status_insights import threshold_decision, weather_reasons

INTERVAL = timedelta(minutes=30)
CHANGE_COOLDOWN = timedelta(seconds=30)
CHANGE_PPM = 100
HISTORY_LIMIT = 288


@dataclass(frozen=True)
class Assessment:
    id: str
    at: datetime
    trigger: str
    facts: dict
    window: str
    routine: tuple


def validate_arm(result, job, weather=None):
    if result is None:
        return
    if not isinstance(result, dict) or set(result) != {'decision', 'reasons'}:
        raise ValueError('Invalid ventilation assessment')
    decision, reasons = result['decision'], result['reasons']
    indoor = supported_reasons(job.facts | {'change20mPpm': job.facts['change20mPpm'] or 0})
    grounded = indoor | weather_reasons(weather)
    if (decision not in DECISIONS or len(reasons) > 3 or len(set(reasons)) != len(reasons)
            or not set(reasons) <= grounded
            or (decision == 'show' and (job.window != 'closed' or not indoor.intersection(reasons)))):
        raise ValueError('Unsupported ventilation assessment')


class AgentSchedule:
    def __init__(self, rows=(), interval=INTERVAL):
        self.rows = list(rows)[-HISTORY_LIMIT:]
        self.interval = interval
        self.current = None
        self.last = None
        self.next_interval = None

    def observe(self, now, facts, window, phase=None):
        if facts is None or window is None:
            self.current = None
            self.last = None
            return None

        minutes = facts['minutesToReturn']
        routine = (None if minutes is None else minutes <= 30, phase)
        previous = self.last
        trigger = self.change(previous, facts, window, routine)
        interval_due = self.next_interval is None or now >= self.next_interval
        if trigger:
            self.current = None
        cooled = previous is None or now >= previous.at + CHANGE_COOLDOWN

        if trigger != 'window_change' and not cooled:
            return None
        if not trigger and previous and (not interval_due or self.job(now)):
            return None
        if interval_due:
            self.next_interval = now + self.interval
        assessment = Assessment(uuid4().hex, now, trigger or 'interval', dict(facts), window, routine)
        self.current = self.last = assessment
        return assessment

    @staticmethod
    def change(previous, facts, window, routine):
        if previous is None:
            return None
        if previous.window != window:
            return 'window_change'
        old_ppm, ppm, threshold = previous.facts['ppm'], facts['ppm'], facts['thresholdPpm']
        trend, old_trend = facts['change20mPpm'], previous.facts['change20mPpm']
        if (abs(ppm - old_ppm) >= CHANGE_PPM or (ppm >= threshold) != (old_ppm >= threshold)
                or (trend is not None and old_trend is not None and abs(trend - old_trend) >= CHANGE_PPM)):
            return 'co2_change'
        if previous.routine != routine:
            return 'routine_change'
        return None

    def job(self, now):
        if self.current and self.current.at <= now < self.current.at + JOB_TTL:
            return self.current
        return None

    def build_record(self, now, job, with_profile, without_profile, screen_on, *, wire_id=None, weather=None):
        if self.job(now) is not job or job is None:
            raise ValueError('Ventilation assessment expired')
        validate_arm(with_profile, job, weather)
        validate_arm(without_profile, job, weather)
        return dict(id=wire_id or job.id, at=now.isoformat(), trigger=job.trigger,
                    facts=dict(job.facts), window=job.window, withProfile=deepcopy(with_profile),
                    withoutProfile=deepcopy(without_profile), screenOn=screen_on,
                    baselineDecision=threshold_decision(job.facts, job.window),
                    **({'weather': dict(weather)} if weather is not None else {}))

    def history_with(self, row):
        return [*self.rows[-(HISTORY_LIMIT - 1):], row]

    def accept(self, job, row):
        self.rows = self.history_with(row)
        if self.current is job:
            self.current = None

    def report(self):
        return list(reversed(self.rows))
