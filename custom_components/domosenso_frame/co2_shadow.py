"""Collect a silent comparison of three CO₂ suggestion policies."""

from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
import json
from math import ceil
from unicodedata import normalize
from uuid import uuid4


LEAD_MINUTES = (45, 30, 15)
SLOT_LENGTH = timedelta(minutes=2)
FOLLOW_UP = timedelta(hours=1)
TREND_WINDOW = timedelta(minutes=20)
HISTORY_LIMIT = 90
DECISIONS = ('show', 'wait', 'skip')
REASONS = ('rising', 'near_threshold', 'history', 'window_closed', 'return_soon')


def timed_event(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def event_title(value):
    return normalize('NFC', value.strip()).casefold() if isinstance(value, str) else ''


def return_schedule(events, tz, end_titles=()):
    """Derive return times without retaining calendar contents."""
    starts = set()
    latest_end = {}
    titles = {event_title(title) for title in end_titles}
    for event in events:
        if not isinstance(event, dict):
            continue
        start, end = (timed_event(event.get(field)) for field in ('start', 'end'))
        if start is None or end is None or start >= end:
            continue
        if not titles:
            starts.add(start)
        elif event_title(event.get('summary')) in titles:
            day = end.astimezone(tz).date()
            latest_end[day] = max(latest_end.get(day, end), end)
    return sorted(latest_end.values() if titles else starts)


def selected_return(returns, now):
    """Use one unambiguous return in the current observation window."""
    candidates = [at for at in returns if at - timedelta(minutes=47) <= now <= at + FOLLOW_UP]
    return candidates[0] if len(candidates) == 1 else None


def supported_reasons(facts):
    checks = {
        'rising': facts['change20mPpm'] > 0,
        'near_threshold': facts['ppm'] >= facts['thresholdPpm'] - 150,
        'history': facts['comparableDays'] >= 3 and facts['highDays'] * 2 >= facts['comparableDays'],
        'window_closed': True,
        'return_soon': facts['minutesToReturn'] <= 30,
    }
    return {reason for reason, supported in checks.items() if supported}


def contextual_rule(facts):
    if facts['ppm'] >= facts['thresholdPpm']:
        return True
    rising = max(0, facts['change20mPpm'])
    return facts['ppm'] + 1.5 * rising >= facts['thresholdPpm'] or 'history' in supported_reasons(facts)


class ShadowStudy:
    """Keep raw samples in memory and persist only completed episode summaries."""

    def __init__(self, *, threshold, hold_seconds, max_age_seconds, tz=timezone.utc, episodes=()):
        self.threshold = threshold
        self.hold = timedelta(seconds=hold_seconds)
        self.max_age = timedelta(seconds=max_age_seconds)
        self.tz = tz
        self.episodes = list(episodes)[-HISTORY_LIMIT:]
        self.current = None
        self.return_at = None
        self.samples = deque(maxlen=4096)
        self.closed_since = None
        self.high_since = None
        self.job_state = None

    def observe(self, now, sample, window, return_at):
        if self.current and now >= self.return_at + FOLLOW_UP:
            horizon = self.return_at + FOLLOW_UP
            # A report just past the horizon cannot establish an earlier event.
            if now <= horizon + self.max_age:
                latest = sample if sample and sample[1] <= horizon else (self.samples[-1] if self.samples else None)
                credible = latest if latest and horizon - self.max_age <= latest[1] <= horizon else None
                self.observe_episode(credible, window)
            else:
                self.current['complete'] = False
            self.finish()
        self.observe_inputs(now, sample, window)
        if self.current and return_at != self.return_at:
            self.current['complete'] = False
            self.finish()
        if not self.current and self.can_start(now, return_at):
            self.return_at = return_at
            self.current = {
                'return_at': return_at.isoformat(), 'threshold_at': None,
                'complete': now < return_at - timedelta(minutes=45) + SLOT_LENGTH,
                'intervened': False, 'slots': [],
            }
            self.high_since = None
        if self.current:
            self.observe_episode(sample, window)
            self.capture_due_slot(now, sample, window)

    def observe_inputs(self, now, sample, window):
        if window == 'closed':
            if self.closed_since is None:
                self.closed_since = now
        else:
            self.closed_since = None
            self.job_state = None
        if sample is None:
            self.samples.clear()
            self.job_state = None
            return
        if not self.samples or sample[1] > self.samples[-1][1]:
            if self.samples and sample[1] - self.samples[-1][1] > self.max_age:
                self.samples.clear()
                self.high_since = None
                if self.current:
                    self.current['complete'] = False
            self.samples.append(sample)
        while self.samples and self.samples[0][1] < now - TREND_WINDOW:
            self.samples.popleft()

    def can_start(self, now, return_at):
        return (
            return_at is not None and return_at - timedelta(minutes=45) <= now < return_at + FOLLOW_UP
            and all(row['return_at'] != return_at.isoformat() for row in self.episodes)
        )

    def observe_episode(self, sample, window):
        if window in ('tilted', 'open'):
            self.current['intervened'] = True
        if sample is None or window is None:
            self.current['complete'] = False
        if sample is None or sample[0] <= self.threshold:
            self.high_since = None
        elif self.high_since is None:
            self.high_since = sample[1]
        elif sample[1] - self.high_since >= self.hold and self.current['threshold_at'] is None:
            self.current['threshold_at'] = self.high_since.isoformat()

    def capture_due_slot(self, now, sample, window):
        slots = self.current['slots']
        for lead in LEAD_MINUTES[len(slots):]:
            due = self.return_at - timedelta(minutes=lead)
            if now < due:
                return
            self.job_state = None
            within_slot = now < due + SLOT_LENGTH
            trend = self.trend() if sample else None
            eligible = within_slot and trend is not None and window == 'closed'
            if not within_slot or trend is None:
                self.current['complete'] = False
            row = {'at': now.isoformat(), 'eligible': eligible, 'baseline': False, 'model': None}
            slots.append(row)
            if eligible:
                facts = self.facts(now, sample, trend)
                row['baseline'] = contextual_rule(facts)
                row['facts'] = facts
                self.job_state = ({'id': uuid4().hex, 'facts': facts}, due + SLOT_LENGTH, row)

    def trend(self):
        if len(self.samples) >= 3 and self.samples[-1][1] - self.samples[0][1] >= timedelta(minutes=15):
            first, last = self.samples[0], self.samples[-1]
            return round((last[0] - first[0]) * TREND_WINDOW / (last[1] - first[1]))
        return None

    def facts(self, now, sample, trend):
        local_start = self.return_at.astimezone(self.tz)
        local_minute = local_start.hour * 60 + local_start.minute
        comparable = []
        for row in reversed(self.episodes):
            previous = timed_event(row['return_at']).astimezone(self.tz)
            previous_minute = previous.hour * 60 + previous.minute
            if row['complete'] and not row['intervened'] and abs(previous_minute - local_minute) <= 60:
                comparable.append(row)
                if len(comparable) == 7:
                    break
        return {
            'minutesToReturn': ceil((self.return_at - now).total_seconds() / 60),
            'ppm': round(sample[0]), 'change20mPpm': trend, 'thresholdPpm': self.threshold,
            'windowClosedMinutes': min(1440, int((now - self.closed_since).total_seconds() / 60)),
            'comparableDays': len(comparable), 'highDays': sum(row['threshold_at'] is not None for row in comparable),
        }

    def finish(self):
        self.current['complete'] &= len(self.current['slots']) == len(LEAD_MINUTES)
        self.episodes.append(self.current)
        del self.episodes[:-HISTORY_LIMIT]
        self.current = self.return_at = self.job_state = None

    def job(self, now):
        if self.job_state:
            job, expires_at, row = self.job_state
            if now < expires_at and row['model'] is None:
                return job
        return None

    def submit(self, now, job_id, decision, reasons):
        job = self.job(now)
        if not job or job['id'] != job_id:
            raise ValueError('Expired CO₂ shadow job')
        unique = set(reasons)
        if (decision not in DECISIONS or len(reasons) > 3 or len(unique) != len(reasons)
                or not unique <= supported_reasons(job['facts']) or (decision == 'show' and not unique)):
            raise ValueError('Invalid CO₂ shadow decision')
        self.job_state[2]['model'] = decision
        self.job_state[2]['reasons'] = sorted(unique)
        self.job_state[2]['model_at'] = now.isoformat()

# Home Status options sit beside the CO2 study; changing them must not discard its saved episodes.
STATUS_SETTINGS = frozenset({'home_status', 'home_status_agent', 'agent_interval_minutes', 'lighting_advisor',
                             'plant_trial', 'plant_audit', 'school_departures', 'school_forecast'})


def study_identity(endpoint, time_zone):
    config = endpoint['co2_proposal']
    settings = config['shadow_study']
    study_config = config | {'shadow_study': {k: v for k, v in settings.items() if k not in STATUS_SETTINGS}}
    return hashlib.sha256(json.dumps({
        'endpoint': endpoint['id'], 'config': study_config, 'timezone': time_zone,
    }, sort_keys=True).encode()).hexdigest()
