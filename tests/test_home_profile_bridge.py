"""Exercise the Frame wire and optional Home Profile provider with fictional HA data."""

import asyncio
from datetime import timedelta
import importlib
import inspect
import sys
from types import SimpleNamespace

import pytest
import voluptuous as vol

from test_home_status import START


PROFILE = 'domosenso_home_profile'
SOURCE = 'calendar.school'
CANDIDATE = {'comparableDays': 3, 'medianDropPpm': 180}
PROJECTION = {
    'adults': 2, 'schoolAgeChildren': 1, 'others': 0, 'workFromHome': 1, 'daytimeCare': 0,
    'country': 'CH', 'daytimeHome': 'usually_someone', 'morningComfort': 'warmer',
    'phase': 'school_morning', 'minutesToPhase': 25,
    'candidate': CANDIDATE, 'confirmedPattern': None,
}


class Connection:
    # Home Assistant's ActiveConnection cannot be weak-referenced.
    __slots__ = ('user', 'results', 'errors', 'subscriptions')

    def __init__(self):
        self.user = SimpleNamespace(is_active=True, permissions=SimpleNamespace(check_entity=lambda *_: True))
        self.results, self.errors, self.subscriptions = [], [], {}

    def send_result(self, _, result):
        self.results.append(result)

    def send_error(self, _, code, message):
        self.errors.append((code, message))


class Store:
    async def async_load(self):
        return None

    def __init__(self, *_args, **_kwargs):
        pass

    def async_delay_save(self, *_args):
        pass


class Profile:
    def __init__(self):
        self.candidate = CANDIDATE
        self.phase = PROJECTION['phase']
        self.revision = 1
        self.enabled = True
        self.outcomes = []
        self.patterns = []
        self.projections = []

    def project(self, now, can_read, scope):
        self.projections.append((now, scope))
        if self.enabled and can_read(SOURCE):
            return PROJECTION | {'candidate': self.candidate, 'phase': self.phase}

    async def async_record_outcome(self, scope, outcome, phase, now):
        self.outcomes.append((scope, outcome, phase, now))
        return True

    async def async_suggest_pattern(self, scope, phase, revision, now):
        self.patterns.append((scope, phase, revision, now))
        return True


class Rig:
    def __init__(self, setup):
        self.profile = Profile()
        self.commands = {}
        self.tasks = []
        self.hass = SimpleNamespace(data={PROFILE: self.profile}, async_create_task=self.create_task)
        self.study = SimpleNamespace(threshold=1000, max_age=timedelta(minutes=5))
        self.config = {'label': 'Dining room'}
        self.endpoint = {'id': 'frame'}
        self.identity = 'a' * 64
        self.now = START
        self.ppm = 1040
        self.window = 'closed'
        self.connection = Connection()
        self.paired = {self.connection}
        self.allowed = True
        self.source_allowed = True
        self.connection.user.permissions.check_entity = lambda entity, policy: (
            entity == SOURCE and policy == 'read' and self.source_allowed
        )
        self.bind = setup

    async def start(self):
        self.home_status = await self.bind.setup(self, self.authorized, self.check_sources, self.register)
        return self

    def register(self, _hass, handler):
        self.commands[handler.route] = handler

    def create_task(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.append(task)
        return task

    def check_sources(self, connection):
        if not self.allowed or not connection.user.is_active:
            raise ValueError('No CO₂ source access')

    def authorized(self, connection):
        if connection not in self.paired:
            raise ValueError('Not paired')
        self.check_sources(connection)

    def tick(self):
        self.home_status.observe(self.now, (self.ppm, self.now), 120,
                                 self.window, self.now + timedelta(minutes=30), True)
        return self.now

    async def call(self, route, version=2, connection=None, denied=False, **fields):
        if connection is None:
            connection = self.connection
        results, errors = len(connection.results), len(connection.errors)
        handler = self.commands['domosenso_frame/' + route]
        message = handler.schema({'id': 1, 'type': handler.route, 'version': version, **fields})
        answer = handler(self.hass, connection, message)
        if inspect.isawaitable(answer):
            await answer
        if denied:
            assert len(connection.results) == results
            assert connection.errors[errors][0] == 'frame_denied'
            return None
        assert len(connection.errors) == errors
        return connection.results[results]

    async def submit(self, job, **fields):
        return await self.call('home_status_result', **({
            'jobId': job['id'], 'decision': 'show', 'reasons': ['rising'],
            'remember': True, 'observation': None,
        } | fields))


@pytest.fixture
def bind(monkeypatch):
    def command(schema):
        def decorate(fn):
            fn.route = next(value for marker, value in schema.items() if marker.schema == 'type')
            fn.schema = vol.Schema({vol.Required('id'): int, **schema})
            return fn
        return decorate

    ws = SimpleNamespace(websocket_command=command, async_response=lambda fn: fn)
    monkeypatch.setitem(sys.modules, 'homeassistant.components', SimpleNamespace(websocket_api=ws))
    monkeypatch.setitem(sys.modules, 'homeassistant.core', SimpleNamespace(callback=lambda fn: fn))
    monkeypatch.setitem(sys.modules, 'homeassistant.helpers.storage', SimpleNamespace(Store=Store))
    monkeypatch.setitem(sys.modules, 'homeassistant.auth.permissions.const', SimpleNamespace(POLICY_READ='read'))
    return importlib.import_module('timer_package.home_status_ha')


def test_paired_projection_negotiation_preserves_legacy_routes(bind):
    async def case():
        rig = await Rig(bind).start()
        browser = Connection()
        assert rig.home_status.capabilities() == {'homeStatusVersion': 1, 'homeStatusContextVersion': 1}
        del rig.hass.data[PROFILE]
        assert rig.home_status.capabilities() == {'homeStatusVersion': 1}
        rig.hass.data[PROFILE] = rig.profile
        v1 = await rig.call('home_status_snapshot', version=1, connection=browser, endpoint='frame')
        assert v1['version'] == 1 and 'context' not in v1
        assert not rig.profile.projections
        with pytest.raises(vol.Invalid):
            await rig.call('home_status_snapshot', connection=browser, endpoint='frame')
        await rig.call('home_status', connection=browser, denied=True)
        assert not rig.profile.projections
        v2 = await rig.call('home_status')
        assert v2['version'] == 2 and v2['context'] == PROJECTION
        assert rig.profile.projections[-1] == (rig.now, rig.identity)
        job_v1 = (await rig.call('home_status_job', version=1))['job']
        job_v2 = (await rig.call('home_status_job'))['job']
        assert 'context' not in job_v1 and job_v2['context'] == PROJECTION
        assert job_v1['id'] != job_v2['id']
        rig.source_allowed = False
        assert (await rig.call('home_status'))['context'] is None
        rig.allowed = False
        await rig.call('home_status', denied=True)
        await rig.call('home_status_snapshot', version=1, connection=browser, endpoint='frame', denied=True)
    asyncio.run(case())


@pytest.mark.parametrize('changed', ['phase', 'evidence', 'revision', 'scope', 'permission', 'grant', 'stale'])
def test_stale_or_unauthorized_context_cannot_submit_observations(bind, changed):
    async def case():
        rig = await Rig(bind).start()
        job = (await rig.call('home_status_job'))['job']
        if changed == 'phase':
            rig.profile.phase = 'school_lunch'
        elif changed == 'evidence':
            rig.profile.candidate = {'comparableDays': 4, 'medianDropPpm': 185}
        elif changed == 'revision':
            rig.profile.revision += 1
        elif changed == 'scope':
            rig.hass.data[PROFILE] = Profile()
        elif changed == 'permission':
            rig.source_allowed = False
        elif changed == 'grant':
            rig.paired.clear()
        else:
            rig.now += timedelta(minutes=3)
        await rig.submit(job, observation='recurring_ventilation', denied=True)
        assert not rig.profile.patterns
    asyncio.run(case())


def test_pattern_requires_the_issued_candidate_and_cannot_be_replayed(bind):
    async def case():
        rig = await Rig(bind).start()
        rig.profile.candidate = None
        job = (await rig.call('home_status_job'))['job']
        await rig.submit(job, observation='recurring_ventilation', denied=True)
        with pytest.raises(vol.Invalid):
            await rig.submit(job, observation={'dropPpm': 180})
        rig.profile.candidate = CANDIDATE
        newer = (await rig.call('home_status_job'))['job']
        assert newer['id'] != job['id']
        second = Connection()
        rig.paired.add(second)
        await rig.submit(newer, observation='recurring_ventilation', connection=second, denied=True)
        assert await rig.submit(newer, observation='recurring_ventilation') == {'recorded': True}
        await rig.submit(newer, observation='recurring_ventilation', denied=True)
        assert rig.profile.patterns == [(rig.identity, 'school_morning', 1, START)]
    asyncio.run(case())


@pytest.mark.parametrize('revoke', [None, 'grant', 'source', 'sharing'])
def test_only_verified_positive_measurement_can_reach_the_profile_and_revocation_stops_write(bind, revoke):
    async def case():
        rig = await Rig(bind).start()
        job = (await rig.call('home_status_job'))['job']
        assert await rig.submit(job) == {'recorded': True}
        rig.now += timedelta(minutes=1)
        rig.window = 'tilted'
        recommendation = (await rig.call('home_status'))['feedbackId']
        assert recommendation == job['id']
        feedback = {'recommendationId': recommendation, 'action': 'ventilated'}
        v1 = await rig.call('home_status_snapshot', version=1, connection=Connection(), endpoint='frame')
        assert v1['feedbackId'] is None and v1['recommendation'] is None and 'context' not in v1
        await rig.call('home_status_feedback', version=1, denied=True, **feedback)
        v2 = await rig.call('home_status_feedback', **feedback)
        assert v2['version'] == 2 and v2['context'] == PROJECTION and v2['trackingVentilation']
        await rig.call('home_status_feedback', **feedback)
        assert not rig.profile.outcomes
        if revoke == 'grant':
            rig.paired.clear()
        elif revoke == 'source':
            rig.source_allowed = False
        elif revoke == 'sharing':
            rig.profile.enabled = False
        for minute in range(2, 17):
            rig.now = START + timedelta(minutes=minute)
            rig.ppm = 1040 - 12 * (minute - 1)
            rig.tick()
        await asyncio.gather(*rig.tasks)
        [legacy] = rig.home_status.policy.saved()['outcomes']
        expected = {'at': rig.now.isoformat(), 'dropPpm': 180, 'minutes': 15}
        assert {key: legacy[key] for key in expected} == expected
        assert rig.profile.outcomes == ([] if revoke else [(rig.identity, expected, 'school_morning', rig.now)])
    asyncio.run(case())

def test_profile_revocation_removes_context_bound_advice_before_feedback(bind):
    async def case():
        rig = await Rig(bind).start()
        job = (await rig.call('home_status_job'))['job']
        await rig.submit(job)
        assert (await rig.call('home_status'))['state'] == 'suggestion'
        rig.source_allowed = False
        snapshot = await rig.call('home_status')
        assert snapshot['state'] == 'monitoring' and snapshot['context'] is None
        assert snapshot['recommendation'] is None and snapshot['feedbackId'] is None
        await rig.call('home_status_feedback', recommendationId=job['id'], action='defer', denied=True)
    asyncio.run(case())


def test_v2_status_keeps_working_when_household_skips_sharing(bind):
    async def case():
        rig = await Rig(bind).start()
        rig.profile.enabled = False
        assert (await rig.call('home_status'))['context'] is None
        job = (await rig.call('home_status_job'))['job']
        assert job['context'] is None
        assert await rig.submit(job) == {'recorded': True}
        snapshot = await rig.call('home_status_feedback', recommendationId=job['id'], action='defer')
        assert snapshot['state'] == 'deferred' and snapshot['version'] == 2 and snapshot['context'] is None
    asyncio.run(case())

def test_connection_disconnect_forgets_issued_job(bind):
    async def case():
        rig = await Rig(bind).start()
        job = (await rig.call('home_status_job'))['job']
        for unsubscribe in rig.connection.subscriptions.values():
            unsubscribe()
        await rig.submit(job, denied=True)
    asyncio.run(case())
