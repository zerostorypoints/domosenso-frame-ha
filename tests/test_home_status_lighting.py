"""The lighting adviser only uses recent lamps-off observations and explicit presence."""

import asyncio
from datetime import timedelta
import importlib
from types import SimpleNamespace

import pytest
import voluptuous as vol

from test_home_profile_bridge import Connection, bind
from test_home_status import START
from test_home_status_agent import AgentRig
from test_home_status_agent_transport import transport_module
from test_timer_api import api_rig

LIGHT, LUX, PRESENCE = 'light.example', 'sensor.example_lux', 'binary_sensor.example_occupancy'
CONFIG = {'label': 'Example lamp', 'light': LIGHT, 'illuminance': LUX, 'presence': PRESENCE}


def at(seconds):
    return START + timedelta(seconds=seconds)


def state(value, *, changed=0, reported=None, **attributes):
    return SimpleNamespace(state=value, last_changed=at(changed), last_reported=at(changed if reported is None else reported),
                           attributes=attributes)


def equipment(config=CONFIG):
    api_rig()
    module = importlib.import_module('timer_package.home_status_lighting')
    states = {}
    return module.LightingAdvisor(config, states.get), states


def inputs(advisor, seconds, *denied):
    return advisor.inputs(at(seconds), lambda entity: entity not in denied)


def test_lamp_lux_must_be_reported_after_an_uninterrupted_minute_off():
    advisor, states = equipment()
    states.update({LIGHT: state('off', changed=10), LUX: state('250', reported=69, unit_of_measurement='lx')})
    advisor.observe(at(71))
    assert inputs(advisor, 71).unlit is None
    states[LUX] = state('240', reported=70, unit_of_measurement='lx')
    advisor.observe(at(71))
    states[LIGHT] = state('on', changed=75)
    states[LUX] = state('750', reported=76, unit_of_measurement='lx')
    advisor.observe(at(76))
    current = inputs(advisor, 76)
    assert current.unlit.value == 240 and current.reasons == ('recent_unlit_lux',)
    assert current.facts(at(76)) == {'lampOnMinutes': 0, 'emptyMinutes': None, 'unlitLux': 240,
                                     'unlitAgeMinutes': 0}
    assert inputs(advisor, 76, LUX).reasons == ()
    assert inputs(advisor, 76, LIGHT) is None
    assert inputs(advisor, 971).unlit is None


def test_optional_presence_stays_unknown_without_a_fresh_direct_observation():
    advisor, states = equipment()
    states[LIGHT] = state('on', changed=5)
    assert inputs(advisor, 920).presence == 'unknown'
    states[PRESENCE] = state('off', changed=30, reported=920, device_class='motion')
    assert inputs(advisor, 930).presence == 'unknown'
    states[PRESENCE].attributes['device_class'] = 'occupancy'
    assert inputs(advisor, 929).reasons == ()
    assert inputs(advisor, 930).reasons == ('room_empty',)
    assert inputs(advisor, 930).facts(at(930))['emptyMinutes'] == 15
    assert inputs(advisor, 930, PRESENCE).presence == 'unknown'
    assert inputs(advisor, 3000).reasons == ()
    states[PRESENCE] = state('on', changed=940, device_class='occupancy')
    assert inputs(advisor, 950).presence == 'occupied'
    assert inputs(advisor, 950).reasons == ()


def test_rejects_lit_or_wrong_unit_or_restored_observations():
    advisor, states = equipment()
    states[LIGHT] = state('on')
    states[LUX] = state('300', reported=80, unit_of_measurement='lx')
    advisor.observe(at(80))
    assert inputs(advisor, 80).unlit is None
    states[LIGHT] = state('off', restored=True)
    advisor.observe(at(80))
    assert inputs(advisor, 80).lamp_on is None
    states[LIGHT] = state('off')
    for value, unit in [('300', 'W'), ('NaN', 'lx'), ('210000', 'lx'), ('-1', 'lx')]:
        states[LUX] = state(value, reported=80, unit_of_measurement=unit)
        advisor.observe(at(80))
        assert inputs(advisor, 80).unlit is None


def test_pending_and_recommendations_are_scoped_deduplicated_and_live():
    advisor, states = equipment()
    owner, other_connection, other_device = object(), object(), object()
    binding, stranger = ('approved-pair',), ('other-pair',)
    states.update({LIGHT: state('off'), LUX: state('220', reported=70, unit_of_measurement='lx')})
    advisor.observe(at(70))
    states[LIGHT] = state('on', changed=90)
    current = inputs(advisor, 100)
    job = advisor.job(at(100), owner, binding, current)
    assert job['reasons'] == ['recent_unlit_lux']
    assert advisor.job(at(101), owner, binding, current)['id'] == job['id']
    assert advisor.job(at(102), other_connection, binding, current) is None
    with pytest.raises(ValueError):
        advisor.submit(at(102), other_device, stranger, current, job['id'], 'show', 'recent_unlit_lux')
    with pytest.raises(ValueError):
        advisor.submit(at(103), owner, binding, current, job['id'], 'show', 'room_empty')
    advisor.submit(at(104), owner, binding, current, job['id'], 'show', 'recent_unlit_lux')
    assert advisor.recommendation(at(104), binding, current) == {'at': at(104).isoformat(), 'reason': 'recent_unlit_lux'}
    assert advisor.recommendation(at(104), stranger, current) is None
    assert advisor.job(at(110), owner, binding, current) is None
    assert advisor.recommendation(at(110), binding, inputs(advisor, 110, LUX)) is None
    states[LIGHT] = state('off', changed=115)
    assert advisor.recommendation(at(116), binding, inputs(advisor, 116)) is None
    states[LIGHT] = state('on', changed=120)
    assert advisor.job(at(121), owner, binding, inputs(advisor, 121))['id'] != job['id']


def test_permission_revocation_and_expired_job_cannot_record_shows():
    advisor, states = equipment()
    owner, binding = object(), ('approved-pair',)
    states.update({LIGHT: state('on'), PRESENCE: state('off', reported=900, device_class='presence')})
    current = inputs(advisor, 900)
    job = advisor.job(at(900), owner, binding, current)
    with pytest.raises(ValueError):
        advisor.submit(at(901), owner, binding, inputs(advisor, 901, PRESENCE), job['id'], 'show', 'room_empty')
    with pytest.raises(ValueError):
        advisor.submit(at(1020), owner, binding, inputs(advisor, 1020), job['id'], 'show', 'room_empty')
    later = advisor.job(at(1020), owner, binding, inputs(advisor, 1020))
    advisor.submit(at(1021), owner, binding, inputs(advisor, 1021), later['id'], 'skip', None)
    assert advisor.recommendation(at(1021), binding, inputs(advisor, 1021)) is None
    assert advisor.job(at(1100), owner, binding, inputs(advisor, 1100)) is None


def test_paired_status_only_exposes_current_lighting_evidence_to_same_device(bind, monkeypatch):
    async def run():
        rig = AgentRig(bind)
        transport = transport_module()
        rig.config['shadow_study']['lighting_advisor'] = {key: value for key, value in CONFIG.items() if key != 'presence'}
        states = {LIGHT: state('off'), LUX: state('250', reported=61, unit_of_measurement='lx')}
        rig.hass.states = states
        rig.hass.http = SimpleNamespace(register_view=lambda _: None)
        monkeypatch.setattr(transport, 'register_view', lambda _hass: None)
        monkeypatch.setattr(transport, 'can_mint', lambda: True)
        other, reconnect = Connection(), Connection()
        approval = {'user': 'example', 'endpoint': 'frame', 'state': 'approved'}
        primary = transport.DeviceBinding('example-a', 'example', 'frame', approval)
        stranger = transport.DeviceBinding('example-b', 'example', 'frame')
        bindings = {rig.connection: primary, reconnect: primary, other: stranger}
        denied = set()
        rig.hass.data['domosenso_frame']['grants'] = SimpleNamespace(records={primary.device: approval})
        rig.connection.user.id = primary.user
        rig.connection.user.permissions.check_entity = lambda entity, policy: entity not in denied and policy == 'read'

        async def find_user(_):
            return rig.connection.user

        def authorized(connection):
            rig.check_sources(connection)
            if connection not in bindings:
                raise ValueError('Not paired')
            return bindings[connection]

        rig.hass.auth = SimpleNamespace(async_get_user=find_user)
        rig.authorized = authorized
        await rig.start()
        assert rig.home_status.capabilities()['homeStatusLightingVersion'] == 1
        rig.now = at(61)
        initial = await rig.call('home_status', version=4)
        assert initial['lighting'] == {'label': 'Example lamp', 'lampOn': False, 'presence': 'unknown',
                                       'unlitLux': 250, 'recommendation': None}
        assert 'lighting' not in await rig.call('home_status', version=3)
        assert 'lighting' not in await rig.call('home_status_snapshot', endpoint='frame')
        assert (await rig.call('home_status_lighting_job'))['job'] is None
        rig.now = at(65)
        states[LIGHT] = state('on', changed=65)
        token = (await rig.call('home_status_agent_session'))['token']
        native = await rig.home_status.agent.authenticate_native(token)
        job = (await rig.home_status.agent.native_dispatch(native, {'action': 'lighting_job', 'version': 1}))['job']
        fields = {'jobId': job['id'], 'decision': 'show', 'reason': 'recent_unlit_lux'}
        await rig.call('home_status_lighting_result', connection=other, denied=True, **fields)
        with pytest.raises(vol.Invalid):
            await rig.call('home_status_lighting_result', **(fields | {'reason': 'turn_off'}))
        assert (await rig.home_status.agent.native_dispatch(native, {'action': 'lighting_result', 'version': 1, **fields})) == {
            'recorded': True,
        }
        visible = await rig.call('home_status', version=4, connection=reconnect)
        assert visible['lighting']['recommendation'] == {'at': rig.now.isoformat(), 'reason': 'recent_unlit_lux'}
        assert (await rig.call('home_status', version=4, connection=other))['lighting']['recommendation'] is None
        denied.add(LUX)
        assert (await rig.call('home_status', version=4))['lighting']['recommendation'] is None
        assert (await rig.call('home_status', version=4))['lighting']['unlitLux'] is None
        denied.add(LIGHT)
        assert (await rig.call('home_status', version=4))['lighting'] is None
        assert await rig.call('home_status_lighting_job') == {'job': None}
        assert (await rig.call('home_status_agent_job'))['job']['facts']['ppm'] == rig.ppm

    asyncio.run(run())


@pytest.mark.parametrize('payload', [
    {'version': 2, 'action': 'lighting_job'},
    {'version': 1, 'action': 'lighting_job', 'entity_id': LIGHT},
    {'version': 1, 'action': 'lighting_result', 'jobId': 'a' * 32, 'decision': 'light.turn_off', 'reason': None},
    {'version': 1, 'action': 'lighting_result', 'jobId': 'a' * 32, 'decision': 'show', 'reason': 'anything'},
    {'version': 1, 'action': 'lighting_result', 'jobId': 'a' * 32, 'decision': 'show'},
])
def test_native_lighting_transport_rejects_arbitrary_requests(payload):
    with pytest.raises((ValueError, vol.Invalid)):
        transport_module().validate_payload(payload)
