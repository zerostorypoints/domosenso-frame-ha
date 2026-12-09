"""Recommendation and measured outcome policy for the on-demand status screen."""

from datetime import timedelta
from math import ceil
from uuid import uuid4

from .co2_shadow import DECISIONS, timed_event


REASONS = ('rising', 'near_threshold', 'return_soon', 'ventilation_memory')
FEEDBACK = ('ventilated', 'defer')
ANALYSIS_TTL = timedelta(minutes=10)
JOB_TTL = timedelta(minutes=2)
FOLLOW_UP = timedelta(minutes=15)
OPENING_GRACE = timedelta(minutes=5)
MEMORY_AGE = timedelta(days=90)
MEMORY_LIMIT = 30
NONCLOSED = ('tilted', 'open')


def supported_reasons(facts):
    return {
        reason for reason, supported in {
            'rising': facts['change20mPpm'] > 0,
            'near_threshold': facts['ppm'] >= facts['thresholdPpm'] - 150,
            'return_soon': facts['minutesToReturn'] is not None and facts['minutesToReturn'] <= 30,
            'ventilation_memory': bool(
                facts['lastVentilationDropPpm'] is not None and facts['lastVentilationDropPpm'] > 0
            ),
        }.items() if supported
    }


class HomeStatus:
    def __init__(self, *, label, threshold, max_age, saved=None):
        saved = saved or {}
        self.label = label
        self.threshold = threshold
        self.max_age = max_age
        self.outcomes = list(saved.get('outcomes', []))[-MEMORY_LIMIT:]
        self.remind_at = timed_event(saved.get('remind_at'))
        self.sample = None
        self.window = None
        self.facts = None
        self.memory = None
        self.material_inputs = None
        self.pending_job = None
        self.analysis = None
        self.offer = None
        self.pending_outcome = None
        self.feedback_receipt = None
        self.opening_sample = None
        self.dirty = False

    def saved(self):
        return {
            'outcomes': self.outcomes,
            'remind_at': self.remind_at.isoformat() if self.remind_at else None,
        }

    def observe(self, now, sample, trend, window, return_at, calendar_fresh, *, agent_mode=False):
        previous_window, previous_sample = self.window, self.sample
        self.window, self.sample = window, sample
        self.opening_sample = (
            (now, sample) if window in NONCLOSED and previous_window == 'closed' and sample
            else self.opening_sample if window in NONCLOSED else None
        )
        if self.remind_at and now >= self.remind_at:
            self.remind_at = None
            self.dirty = True
        kept = [
            row for row in self.outcomes
            if (at := timed_event(row['at'])) and now - MEMORY_AGE <= at <= now
        ]
        if kept != self.outcomes:
            self.outcomes = kept
            self.dirty = True
        outcome = self.observe_outcome(now, previous_sample)
        if self.offer and now >= self.offer['expires_at']:
            self.offer = None
        if not sample or (not calendar_fresh and not agent_mode):
            self.offer = None
        minutes = ceil((return_at - now).total_seconds() / 60) if return_at and calendar_fresh else None
        upcoming = minutes if minutes is not None and 0 <= minutes <= 45 else None
        self.facts = (
            {'ppm': round(sample[0]), 'change20mPpm': trend, 'thresholdPpm': self.threshold,
             'minutesToReturn': upcoming} if sample else None
        )
        self.memory = next((
            row for row in reversed(self.outcomes)
            if sample and abs(row['startPpm'] - sample[0]) <= 200 and row['beforeReturn'] == (upcoming is not None)
        ), None)

        if agent_mode:
            self.pending_job = self.material_inputs = None
            if self.offer and window == 'closed':
                current = self.assessment_facts()
                if current is None or not set(self.offer['reasons']) <= supported_reasons(
                    current | {'change20mPpm': current['change20mPpm'] or 0},
                ):
                    self.clear_agent_offer()
            if self.offer is None or window != 'closed' or self.remind_at or self.pending_outcome:
                self.analysis = None
            return outcome

        forecast = trend is not None and sample and sample[0] + 1.5 * max(0, trend) >= self.threshold
        eligible = (self.facts and calendar_fresh and window == 'closed' and trend is not None
                    and not self.remind_at and not self.pending_outcome and
                    (sample[0] >= self.threshold or (upcoming is not None and forecast)))
        if not eligible:
            self.material_inputs = self.pending_job = self.analysis = None
            return outcome
        job_facts = self.assessment_facts()
        material = (
            return_at if upcoming is not None else None, job_facts['ppm'] // 100, trend // 100,
            sample[0] >= self.threshold, tuple(sorted(supported_reasons(job_facts))),
            self.memory['at'] if self.memory else None,
        )
        if material != self.material_inputs:
            self.material_inputs = material
            # The resident may already be acting on the former advice. Its
            # feedback becomes available again only after an observed opening.
            self.pending_job = self.analysis = None
        if self.analysis and now >= self.analysis['expires_at']:
            self.analysis = None
        if self.job(now) is None and self.analysis is None:
            self.pending_job = {'id': uuid4().hex, 'facts': job_facts, 'expires_at': now + JOB_TTL}
        return outcome

    def assessment_facts(self):
        if self.facts is None:
            return None
        return self.facts | {
            'lastVentilationDropPpm': self.memory['dropPpm'] if self.memory else None,
            'lastVentilationMinutes': self.memory['minutes'] if self.memory else None,
        }

    def clear_agent_offer(self):
        self.analysis = self.offer = None

    def accept_agent_assessment(self, now, row):
        if self.window != 'closed' or not self.sample or self.remind_at or self.pending_outcome:
            return None
        result = row['withProfile']
        if not result or result['decision'] != 'show':
            self.clear_agent_offer()
            return None
        offer = {
            'id': row['id'], 'decision': 'show', 'reasons': [r for r in result['reasons'] if r in REASONS],
            'created_at': now, 'expires_at': now + ANALYSIS_TTL, 'remember': True,
            'before_return': row['facts']['minutesToReturn'] is not None,
        }
        self.analysis = self.offer = offer
        return offer

    def job(self, now):
        job = self.pending_job
        if not job or now >= job['expires_at']:
            return None
        return {'id': job['id'], 'facts': job['facts']}

    def submit(self, now, job_id, decision, reasons, remember, *, recommendation_id=None):
        job = self.job(now)
        if not job or job['id'] != job_id:
            raise ValueError('Status analysis expired')
        if (decision not in DECISIONS or len(reasons) > 3 or len(set(reasons)) != len(reasons)
                or not set(reasons) <= supported_reasons(job['facts'])
                or (decision == 'show' and not reasons) or (remember and decision != 'show')):
            raise ValueError('Status analysis is unsupported by its facts')
        self.pending_job = None
        self.analysis = {
            'id': recommendation_id or job_id, 'decision': decision, 'reasons': list(reasons), 'created_at': now,
            'expires_at': now + ANALYSIS_TTL, 'remember': remember,
            'before_return': job['facts']['minutesToReturn'] is not None,
        }
        self.offer = self.analysis if decision == 'show' else None

    def feedback(self, now, recommendation_id, action, *, outcome_origin=None):
        receipt = (recommendation_id, action)
        if self.feedback_receipt == receipt:
            return
        offer = self.offer
        if not offer or offer['id'] != recommendation_id or now >= offer['expires_at'] or action not in FEEDBACK:
            raise ValueError('Status feedback expired')
        outcome = None
        if action == 'defer':
            if self.window != 'closed' or self.analysis is not offer:
                raise ValueError('Status suggestion no longer active')
            self.remind_at = now + FOLLOW_UP
            self.dirty = True
        elif self.feedback_id(now) == recommendation_id:
            self.pending_outcome = {
                'reported_at': now, 'before_return': offer['before_return'], 'opening': None,
                'origin': outcome_origin,
            }
            outcome = self.observe_outcome(now, self.sample)
        else:
            raise ValueError('Status feedback no longer active')
        self.feedback_receipt = receipt
        self.offer = self.analysis = self.pending_job = self.material_inputs = None
        return outcome

    def observe_outcome(self, now, previous_sample):
        pending = self.pending_outcome
        if not pending:
            return
        opening = pending['opening'] or self.opening_sample
        if opening and abs(opening[0] - pending['reported_at']) <= OPENING_GRACE:
            pending['opening'] = opening
        if not pending['opening']:
            if now >= pending['reported_at'] + OPENING_GRACE:
                self.pending_outcome = None
            return
        opened_at, initial = pending['opening']
        if (self.sample is None or self.window is None or
                (previous_sample and self.sample[1] - previous_sample[1] > self.max_age)):
            self.pending_outcome = None
            return
        due = opened_at + FOLLOW_UP
        if self.sample[1] < due and now <= due + self.max_age:
            return
        self.pending_outcome = None
        if due <= self.sample[1] <= due + self.max_age:
            row = {
                'at': self.sample[1].isoformat(), 'startPpm': round(initial[0]),
                'dropPpm': round(initial[0] - self.sample[0]),
                'minutes': ceil((self.sample[1] - opened_at).total_seconds() / 60),
                'beforeReturn': pending['before_return'],
            }
            self.outcomes = (self.outcomes + [row])[-MEMORY_LIMIT:]
            self.dirty = True
            if pending['origin'] and row['dropPpm'] > 0:
                return pending['origin'], {key: row[key] for key in ('at', 'dropPpm', 'minutes')}

    def feedback_id(self, now):
        offer = self.offer
        if not (offer and offer['remember'] and now < offer['expires_at']):
            return None
        if self.analysis is offer or (self.opening_sample and self.opening_sample[0] >= offer['created_at']):
            return offer['id']
        return None

    def snapshot(self, now):
        offer = self.offer
        recommendation = None
        if offer and self.analysis is offer and now < offer['expires_at']:
            recommendation = {
                'id': offer['id'], 'reasons': offer['reasons'], 'remember': offer['remember'],
                'createdAt': offer['created_at'].isoformat(), 'expiresAt': offer['expires_at'].isoformat(),
            }
        if not self.sample or not self.window:
            state = 'unavailable'
        elif self.window in NONCLOSED:
            state = 'ventilating'
        elif self.remind_at and now < self.remind_at:
            state = 'deferred'
        elif recommendation:
            state = 'suggestion'
        elif self.job(now):
            state = 'analysis'
        else:
            state = 'monitoring'
        return {
            'version': 1, 'state': state, 'label': self.label, 'window': self.window,
            'observedAt': self.sample[1].isoformat() if self.sample else None,
            'facts': self.facts, 'recommendation': recommendation,
            'feedbackId': self.feedback_id(now),
            'remindAt': self.remind_at.isoformat() if self.remind_at else None,
            'lastVentilation': {k: self.memory[k] for k in ('at', 'dropPpm', 'minutes')} if self.memory else None,
            'trackingVentilation': self.pending_outcome is not None,
        }
