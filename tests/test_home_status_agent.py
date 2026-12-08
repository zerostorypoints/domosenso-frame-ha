"""The opted-in agent compares the same private input without dropping existing security fences."""

import asyncio
from datetime import timedelta
import importlib

import pytest

from test_home_profile_bridge import PROFILE, PROJECTION, Connection, Rig, Store, bind
from test_home_status import START
from test_timer_api import api_rig


WAIT = {'decision': 'wait', 'reasons': []}
SHOW = {'decision': 'show', 'reasons': ['return_soon']}
FACTS = {'ppm': 591, 'change20mPpm': 12, 'thresholdPpm': 1000, 'minutesToReturn': None,
         'lastVentilationDropPpm': None, 'lastVentilationMinutes': None}


def policy(rows=(), **options):
    api_rig()
    module = importlib.import_module('timer_package.home_status_agent')
    return module.AgentSchedule(rows, **options)


def record(agent, now, job, with_profile, without_profile, screen_on):
    row = agent.build_record(now, job, with_profile, without_profile, screen_on)
    agent.accept(job, row)
    return row


def test_regular_evaluation_stays_active_at_low_co2_and_jitter_does_not_retrigger():
    agent = policy(interval=timedelta(minutes=5))
    agent.observe(START, FACTS, 'closed')
    first = agent.job(START)
    assert first.facts == FACTS and first.trigger == 'interval'
    record(agent, START, first, WAIT, None, False)
    later = START + timedelta(minutes=4, seconds=59)
    agent.observe(later, FACTS | {'ppm': 604}, 'closed')
    assert agent.job(later) is None
    due = START + timedelta(minutes=5)
    agent.observe(due, FACTS | {'ppm': 604}, 'closed')
    assert agent.job(due).trigger == 'interval'
    assert agent.report()[0]['screenOn'] is False


def test_unchanged_readings_are_reassessed_every_thirty_minutes_by_default():
    agent = policy()
    agent.observe(START, FACTS, 'closed')
    record(agent, START, agent.job(START), WAIT, None, False)
    for minutes in (5, 15, 29):
        later = START + timedelta(minutes=minutes)
        agent.observe(later, FACTS | {'ppm': 604}, 'closed')
        assert agent.job(later) is None
    due = START + timedelta(minutes=30)
    agent.observe(due, FACTS | {'ppm': 604}, 'closed')
    assert agent.job(due).trigger == 'interval'


def test_meaningful_changes_still_start_a_job_between_intervals():
    agent = policy()
    agent.observe(START, FACTS, 'closed')
    record(agent, START, agent.job(START), WAIT, None, False)
    later = START + timedelta(minutes=10)
    agent.observe(later, FACTS | {'ppm': 720}, 'closed')
    assert agent.job(later).trigger == 'co2_change'


def test_changes_are_debounced_except_window_transitions_and_stale_jobs_are_cancelled():
    agent = policy()
    agent.observe(START, FACTS, 'closed')
    first = agent.job(START)
    assert first is not None
    record(agent, START, first, WAIT, WAIT, True)
    later = START + timedelta(seconds=10)
    agent.observe(later, FACTS | {'ppm': 711}, 'closed')
    assert agent.job(later) is None
    change_at = START + timedelta(seconds=30)
    agent.observe(change_at, FACTS | {'ppm': 711}, 'closed')
    second = agent.job(change_at)
    assert second.trigger == 'co2_change'
    opened = change_at + timedelta(seconds=1)
    agent.observe(opened, FACTS | {'ppm': 711}, 'tilted')
    third = agent.job(opened)
    assert third is not second and third.trigger == 'window_change'
    with pytest.raises(ValueError):
        record(agent, opened, second, WAIT, WAIT, True)
    agent.observe(opened, None, None)
    assert agent.job(opened) is None
    with pytest.raises(ValueError):
        record(agent, opened, third, WAIT, WAIT, True)


def test_crossing_the_return_window_is_meaningful():
    agent = policy()
    agent.observe(START, FACTS | {'minutesToReturn': 31}, 'closed')
    record(agent, START, agent.job(START), WAIT, WAIT, True)
    before = START + timedelta(minutes=1)
    agent.observe(before, FACTS | {'minutesToReturn': 30}, 'closed')
    assert agent.job(before).trigger == 'routine_change'


def test_profile_phase_starts_a_new_job_without_any_ppm_change():
    agent = policy()
    agent.observe(START, FACTS, 'closed')
    record(agent, START, agent.job(START), WAIT, WAIT, True)
    now = START + timedelta(minutes=1)
    agent.observe(now, FACTS, 'closed', phase='school_lunch')
    assert agent.job(now).trigger == 'routine_change'


def test_saved_history_is_bounded_and_report_is_newest_first():
    source = [{'marker': n} for n in range(300)]
    agent = policy(source)
    assert len(agent.report()) == 288 and agent.report()[0] == {'marker': 299}
    agent.observe(START, FACTS, 'closed')
    new = record(agent, START, agent.job(START), WAIT, WAIT, True)
    assert agent.report()[0] == new and agent.report()[-1] == {'marker': 13}


def test_invalid_arms_cannot_influence_offer_or_store_and_records_have_no_context():
    agent = policy()
    agent.observe(START, FACTS | {'change20mPpm': None}, 'closed')
    job = agent.job(START)
    for invalid in (SHOW, {'decision': 'show', 'reasons': []}, {'decision': 'skip', 'reasons': ['rising']}):
        with pytest.raises(ValueError):
            record(agent, START, job, invalid, WAIT, True)
    row = record(agent, START, job, None, WAIT, False)
    assert row['withProfile'] is None and row['withoutProfile'] == WAIT
    assert 'context' not in row
    with pytest.raises(ValueError):
        record(agent, START, job, None, WAIT, False)


class AgentRig(Rig):
    def __init__(self, setup, *, enabled=True):
        super().__init__(setup)
        self.config['shadow_study'] = {'home_status': True, 'home_status_agent': enabled}
        self.ppm = 596
        self.calendar_fresh = True
        self.hass.data['domosenso_frame'] = {'endpoints': {'frame': self.endpoint, 'other': {'id': 'other'}}}

    def tick(self):
        self.home_status.observe(self.now, (self.ppm, self.now), 120,
                                 self.window, self.now + timedelta(minutes=30), self.calendar_fresh)
        return self.now

    async def call(self, route, version=1, **fields):
        return await super().call(route, version, **fields)


async def save(self, payload):
    self.saved = payload


def test_paired_agent_uses_both_arms_and_publishes_valid_offer_to_frame_only(bind, monkeypatch):
    monkeypatch.setattr(Store, 'async_save', save, raising=False)

    async def case():
        rig = await AgentRig(bind).start()
        assert rig.home_status.capabilities()['homeStatusAgentVersion'] == 1
        assert (await rig.call('home_status_job', version=2))['job'] is None
        job = (await rig.call('home_status_agent_job'))['job']
        assert job['context'] == PROJECTION and job['facts']['ppm'] == 596
        assert (await rig.call('home_status_agent_job'))['job']['id'] == job['id']
        fields = {'jobId': job['id'], 'withProfile': SHOW, 'withoutProfile': WAIT, 'screenOn': False}
        await rig.call('home_status_agent_result', connection=Connection(), denied=True, **fields)
        assert (await rig.call('home_status_agent_result', **fields)) == {'recorded': True}
        with_profile = await rig.call('home_status', version=2)
        assert with_profile['recommendation']['id'] == job['id']
        assert (await rig.call('home_status_snapshot', endpoint='frame'))['recommendation'] is None
        await rig.call('home_status_agent_result', denied=True, **fields)
        await rig.call('home_status_agent_report', endpoint='frame', denied=True)
        admin = Connection()
        admin.user.is_admin = True
        report = await rig.call('home_status_agent_report', endpoint='frame', connection=admin)
        assert report['enabled'] is True
        row, = report['rows']
        assert row['id'] == job['id'] and row['withProfile'] == SHOW and row['withoutProfile'] == WAIT
        assert not row['screenOn'] and 'context' not in row
        assert rig.home_status.agent.store.saved['rows'] == [row]
        assert await rig.call('home_status_agent_report', endpoint='other', connection=admin) == {
            'enabled': False, 'rows': [],
        }
        rig.now += timedelta(seconds=10)
        rig.window = 'tilted'
        opened = await rig.call('home_status', version=2)
        assert opened['recommendation'] is None and opened['feedbackId'] == job['id']

    asyncio.run(case())


@pytest.mark.parametrize('change', ['profile', 'permission', 'grant', 'expired'])
def test_agent_cannot_accept_a_replayed_or_out_of_scope_job(bind, monkeypatch, change):
    monkeypatch.setattr(Store, 'async_save', save, raising=False)

    async def case():
        rig = await AgentRig(bind).start()
        job = (await rig.call('home_status_agent_job'))['job']
        if change == 'profile':
            rig.profile.revision += 1
        elif change == 'permission':
            rig.source_allowed = False
        elif change == 'grant':
            rig.paired.clear()
        else:
            rig.now += timedelta(minutes=3)
        await rig.call('home_status_agent_result', denied=True, jobId=job['id'],
                       withProfile=SHOW, withoutProfile=WAIT, screenOn=True)
        assert rig.home_status.agent.schedule.report() == []

    asyncio.run(case())


def test_disabled_agent_does_not_advertise_or_create_jobs(bind):
    async def case():
        rig = await AgentRig(bind, enabled=False).start()
        assert 'homeStatusAgentVersion' not in rig.home_status.capabilities()
        await rig.call('home_status_agent_job', denied=True)
        admin = Connection()
        admin.user.is_admin = True
        assert await rig.call('home_status_agent_report', endpoint='frame', connection=admin) == {
            'enabled': False, 'rows': [],
        }
        del rig.hass.data[PROFILE]
        assert rig.home_status.capabilities() == {'homeStatusVersion': 1}

    asyncio.run(case())


def test_fresh_co2_cadence_survives_calendar_outage_and_old_return_offer_clears(bind, monkeypatch):
    monkeypatch.setattr(Store, 'async_save', save, raising=False)

    async def case():
        rig = await AgentRig(bind).start()
        job = (await rig.call('home_status_agent_job'))['job']
        await rig.call('home_status_agent_result', jobId=job['id'], withProfile=SHOW,
                       withoutProfile=WAIT, screenOn=False)
        assert (await rig.call('home_status', version=2))['recommendation']
        rig.calendar_fresh = False
        rig.now += timedelta(minutes=5)
        snapshot = await rig.call('home_status', version=2)
        assert snapshot['facts']['minutesToReturn'] is None and snapshot['recommendation'] is None
        job = (await rig.call('home_status_agent_job'))['job']
        assert job['facts']['ppm'] == 596 and job['facts']['minutesToReturn'] is None
        show = {'decision': 'show', 'reasons': ['rising']}
        assert await rig.call('home_status_agent_result', jobId=job['id'], withProfile=show,
                              withoutProfile=WAIT, screenOn=False) == {'recorded': True}
        assert (await rig.call('home_status', version=2))['recommendation']['reasons'] == ['rising']

    asyncio.run(case())


def test_configured_agent_interval_sets_the_next_unchanged_assessment(bind, monkeypatch):
    monkeypatch.setattr(Store, 'async_save', save, raising=False)

    async def case():
        rig = AgentRig(bind)
        rig.config['shadow_study']['agent_interval_minutes'] = 10
        await rig.start()
        job = (await rig.call('home_status_agent_job'))['job']
        assert await rig.call('home_status_agent_result', jobId=job['id'], withProfile=WAIT,
                              withoutProfile=WAIT, screenOn=False) == {'recorded': True}
        rig.now += timedelta(minutes=9)
        assert (await rig.call('home_status_agent_job'))['job'] is None
        rig.now += timedelta(minutes=1)
        assert (await rig.call('home_status_agent_job'))['job']['id'] != job['id']

    asyncio.run(case())


def test_agent_interval_does_not_reset_the_co2_study(bind):
    module = importlib.import_module('timer_package.co2_shadow')
    endpoint = {'id': 'fictional-frame', 'co2_proposal': {'sensor': 'sensor.demo_co2', 'threshold_ppm': 1000,
                'shadow_study': {'calendar': 'calendar.fictional', 'window': 'binary_sensor.fictional_window'}}}
    tuned = {**endpoint, 'co2_proposal': {**endpoint['co2_proposal'], 'shadow_study': {
        **endpoint['co2_proposal']['shadow_study'], 'agent_interval_minutes': 10}}}
    assert module.study_identity(tuned, 'UTC') == module.study_identity(endpoint, 'UTC')
