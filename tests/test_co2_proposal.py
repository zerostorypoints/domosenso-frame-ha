"""Fictional CO₂ scenario using the production shared-timer executor."""
import asyncio
import importlib
from datetime import timedelta
from types import SimpleNamespace

import pytest

from test_timer_api import api_rig

SENSOR = 'sensor.demo_co2'
TIMER = 'timer.demo'
CONFIG = {
    'sensor': SENSOR, 'timer': TIMER, 'label': 'Demo room', 'threshold_ppm': 1000,
    'hold_seconds': 60, 'max_age_seconds': 30, 'duration_seconds': 60, 'snooze_seconds': 30,
}
MESSAGE = {'version': 1, 'endpoint': 'frame'}


def lab():
    module = importlib.import_module('timer_package.co2_proposal')
    r, hass, connection, _ = api_rig()
    r.endpoint['co2_proposal'] = CONFIG
    state = hass.data['domosenso_frame']
    state.update(endpoints={'frame': r.endpoint}, timer_source_verified=lambda entity: entity == TIMER)
    state['co2_proposals'] = {'frame': module.Proposal(CONFIG, r.engine.now)}
    return module, r, hass, connection


def report(r, value, seconds=0, *, unit='ppm'):
    r.now += timedelta(seconds=seconds)
    r.states[SENSOR] = SimpleNamespace(state=str(value), last_reported=r.now,
        attributes={'unit_of_measurement': unit, 'device_class': 'carbon_dioxide'})


def current(module, hass, connection):
    return module.snapshot(hass, connection, MESSAGE, 'read', 'control')['proposal']


def decision(module, hass, connection, proposal, choice):
    return module.decide(hass, connection, MESSAGE | {'proposalId': proposal['id'], 'choice': choice}, 'read', 'control')


def offer(module, r, hass, connection):
    for seconds in (0, 20, 20, 20):
        report(r, 1250, seconds)
        result = current(module, hass, connection)
    return result


def test_proposal_requires_continuous_fresh_co2_and_rearms_after_clear():
    module, r, hass, connection = lab()
    report(r, 1300)
    assert current(module, hass, connection) is None
    report(r, 1300, 100)
    assert current(module, hass, connection) is None
    for _ in range(2):
        report(r, 1300, 20)
        assert current(module, hass, connection) is None
    report(r, 1300, 20)
    proposal = current(module, hass, connection)
    assert proposal['co2'] == 1300 and proposal['heldSeconds'] == 60
    assert proposal['state'] == 'offered' and proposal['canStart']
    report(r, 925)
    assert current(module, hass, connection) is None
    assert offer(module, r, hass, connection)['id'] != proposal['id']


def test_one_report_cannot_establish_sustained_high_co2():
    module, r, hass, connection = lab()
    pilot = hass.data['domosenso_frame']['co2_proposals']['frame']
    pilot.config = r.endpoint['co2_proposal'] = CONFIG | {'hold_seconds': 10}
    report(r, 1250)
    assert current(module, hass, connection) is None
    r.now += timedelta(seconds=15)
    assert current(module, hass, connection) is None
    report(r, 1250)
    assert current(module, hass, connection)['state'] == 'offered'


def test_snooze_dismiss_and_restart_of_episode_do_not_start_the_timer():
    async def scenario():
        module, r, hass, connection = lab()
        proposal = offer(module, r, hass, connection)
        assert (await decision(module, hass, connection, proposal, 'snooze'))['proposal'] is None
        report(r, 1270, 20)
        assert current(module, hass, connection) is None
        report(r, 1270, 10)
        resumed = current(module, hass, connection)
        assert resumed['id'] != proposal['id']
        with pytest.raises(ValueError):
            await decision(module, hass, connection, proposal, 'start')
        assert (await decision(module, hass, connection, resumed, 'dismiss'))['proposal'] is None
        report(r, 1280, 20)
        assert current(module, hass, connection) is None
        report(r, 900)
        assert current(module, hass, connection) is None
        assert offer(module, r, hass, connection)['id'] != proposal['id']
        assert r.calls == []
    asyncio.run(scenario())


def test_two_clients_start_one_helper_and_result_requires_report_after_finish():
    async def scenario():
        module, r, hass, connection = lab()
        proposal = offer(module, r, hass, connection)
        other = type(connection)()
        await asyncio.gather(*(decision(module, hass, client, proposal, 'start') for client in (connection, other)))
        assert r.calls == [('start', {'entity_id': TIMER, 'duration': 60})]
        assert current(module, hass, connection)['state'] == 'timing'
        report(r, 1150, 40)
        r.now += timedelta(seconds=20)
        r.states[TIMER] = r.state('idle')
        r.engine.observe(TIMER, r.states[TIMER], event='timer.finished', event_at=r.now)
        assert current(module, hass, connection)['state'] == 'checking'
        report(r, 880, 1)
        result = current(module, hass, connection)
        assert (result['state'], result['outcome'], result['before'], result['after']) == ('result', 'observed', 1250, 880)
    asyncio.run(scenario())


def test_delayed_timer_completion_requires_a_report_after_completion_is_known():
    async def scenario():
        module, r, hass, connection = lab()
        proposal = offer(module, r, hass, connection)
        await decision(module, hass, connection, proposal, 'start')
        report(r, 1150, 65)
        assert current(module, hass, connection)['state'] == 'timing'
        r.now += timedelta(seconds=5)
        r.states[TIMER] = r.state('idle')
        r.engine.observe(TIMER, r.states[TIMER], event='timer.finished', event_at=r.now)
        assert current(module, hass, connection)['state'] == 'checking'
        report(r, 910, 1)
        assert current(module, hass, connection)['after'] == 910
    asyncio.run(scenario())


def test_first_report_after_real_completion_is_valid_before_the_next_card_refresh():
    async def scenario():
        module, r, hass, connection = lab()
        proposal = offer(module, r, hass, connection)
        await decision(module, hass, connection, proposal, 'start')
        r.now += timedelta(seconds=60)
        r.states[TIMER] = r.state('idle')
        r.engine.observe(TIMER, r.states[TIMER], event='timer.finished', event_at=r.now)
        report(r, 905, 2)
        result = current(module, hass, connection)
        assert (result['outcome'], result['after']) == ('observed', 905)
    asyncio.run(scenario())


def test_write_requires_control_keeps_busy_timer_and_rejects_client_arguments():
    async def scenario():
        module, r, hass, connection = lab()
        proposal = offer(module, r, hass, connection)
        connection.user.permissions.check_entity = lambda _entity, policy: policy == 'read'
        assert current(module, hass, connection)['canDecide'] is False
        with pytest.raises(ValueError): await decision(module, hass, connection, proposal, 'start')
        connection.user.permissions.check_entity = lambda *_: True
        with pytest.raises(ValueError):
            await module.decide(hass, connection, MESSAGE | {'proposalId': proposal['id'], 'choice': 'start', 'duration': 5}, 'read', 'control')
        r.states[TIMER] = r.state('active', deadline=(r.now + timedelta(seconds=10)).isoformat())
        assert current(module, hass, connection)['canStart'] is False
        with pytest.raises(ValueError): await decision(module, hass, connection, proposal, 'start')
        assert r.calls == []
    asyncio.run(scenario())


def test_disappearing_sensor_during_durable_pending_start_prevents_dispatch():
    async def scenario():
        module, r, hass, connection = lab()
        proposal = offer(module, r, hass, connection)
        persist = r.engine.persist

        async def invalidate(value):
            await persist(value)
            r.states.pop(SENSOR, None)

        r.engine.persist = invalidate
        result = await decision(module, hass, connection, proposal, 'start')
        assert r.calls == []
        assert result['proposal']['outcome'] == 'unknown'
    asyncio.run(scenario())
