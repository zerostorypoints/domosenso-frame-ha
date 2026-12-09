"""Native agent transport issues bounded, replaceable sessions for approved devices."""

import asyncio
import importlib
from types import SimpleNamespace

import pytest
import voluptuous as vol

from test_home_profile_bridge import PROFILE, Connection, Profile, Store, bind
from test_home_status_agent import AgentRig, SHOW, WAIT, save
from test_timer_api import api_rig


def transport_module():
    api_rig()
    return importlib.import_module('timer_package.home_status_agent_transport')


def test_session_rotation_expiry_limit_and_scope():
    transport = transport_module()
    now = [1.0]
    retired = []
    sessions = transport.AgentSessions(retired.append, clock=lambda: now[0], limit=2)
    first = transport.DeviceBinding('deviceA', 'userA', 'endpointA')
    second = transport.DeviceBinding('deviceB', 'userA', 'endpointA')
    third = transport.DeviceBinding('deviceC', 'userA', 'endpointA')
    original = sessions.issue(first)
    assert original['expiresIn'] == 86400
    assert sessions.resolve(original['token']).binding == first
    replacement = sessions.issue(first)
    assert replacement['token'] != original['token']
    assert retired[0].binding == first
    with pytest.raises(ValueError):
        sessions.resolve(original['token'])
    sessions.issue(second)
    with pytest.raises(ValueError):
        sessions.issue(third)
    now[0] += 86400
    with pytest.raises(ValueError):
        sessions.resolve(replacement['token'])
    assert sessions.resolve(sessions.issue(third)['token']).binding == third


@pytest.mark.parametrize('body', [
    {'version': True, 'action': 'job'},
    {'version': 3, 'action': 'job'},
    {'version': 1, 'action': 'job', 'entity_id': 'sensor.fictional'},
    {'version': 1, 'action': 'call_service'},
    {'version': 1, 'action': 'result', 'jobId': '0' * 32, 'withProfile': None,
     'withoutProfile': None, 'screenOn': 1},
    {'version': 1, 'action': 'result', 'jobId': '0' * 32, 'withProfile': None,
     'withoutProfile': {'decision': 'skip', 'reasons': [], 'freeText': 'private'}, 'screenOn': False},
])
def test_native_export_is_strictly_limited_to_the_agent_contract(body):
    with pytest.raises((ValueError, vol.Invalid)):
        transport_module().validate_payload(body)


def test_native_offer_visible_and_actionable_only_to_same_paired_device(bind, monkeypatch):
    monkeypatch.setattr(Store, 'async_save', save, raising=False)
    binding = transport_module().DeviceBinding

    async def case():
        rig = AgentRig(bind)
        first = binding('deviceA', 'userA', 'frame')
        other = binding('deviceB', 'userA', 'frame')
        replacement, stranger = Connection(), Connection()
        paired = {rig.connection: first, replacement: first, stranger: other}

        def paired_scope(connection):
            rig.check_sources(connection)
            if connection not in paired:
                raise ValueError('Not paired')
            return paired[connection]

        rig.authorized = paired_scope
        rig.hass.data['domosenso_frame']['grants'] = SimpleNamespace(records={
            first.device: {'user': first.user, 'endpoint': first.endpoint, 'state': 'approved'},
        })
        async def find_user(user_id):
            return rig.connection.user if user_id == first.user else None
        rig.hass.auth = SimpleNamespace(async_get_user=find_user)
        rig.connection.user.id = first.user
        rig.hass.http = SimpleNamespace(register_view=lambda _: None)
        transport = transport_module()
        monkeypatch.setattr(transport, 'register_view', lambda _hass: None)
        monkeypatch.setattr(transport, 'can_mint', lambda: True)
        await rig.start()
        assert rig.home_status.capabilities()['homeStatusAgentTransportVersion'] == 1

        session = (await rig.call('home_status_agent_session'))['token']
        agent = rig.home_status.agent
        native = await agent.authenticate_native(session)
        job = await agent.native_dispatch(native, {'version': 1, 'action': 'job'})
        fields = {'version': 1, 'action': 'result', 'jobId': job['job']['id'],
                  'withProfile': SHOW, 'withoutProfile': WAIT, 'screenOn': False}
        assert await agent.native_dispatch(native, fields) == {'recorded': True}
        seen = await rig.call('home_status', version=2, connection=replacement)
        assert seen['recommendation']['id'] == fields['jobId']
        hidden = await rig.call('home_status', version=2, connection=stranger)
        assert hidden['recommendation'] is None
        feedback = {'recommendationId': fields['jobId'], 'action': 'defer'}
        await rig.call('home_status_feedback', version=2, connection=stranger, denied=True, **feedback)
        assert (await rig.call('home_status_feedback', version=2, connection=replacement, **feedback))['state'] == 'deferred'
        rig.hass.data['domosenso_frame']['grants'].records[first.device]['state'] = 'revoked'
        with pytest.raises(ValueError):
            await agent.authenticate_native(session)

    asyncio.run(case())


def test_cleartext_http_is_limited_to_loopback():
    check = transport_module().secure_channel
    assert check(SimpleNamespace(secure=False, remote='127.0.0.1'))
    assert check(SimpleNamespace(secure=False, remote='::1'))
    assert not check(SimpleNamespace(secure=False, remote='192.0.2.41'))
    assert not check(SimpleNamespace(secure=False, remote=None))
    assert check(SimpleNamespace(secure=True, remote='192.0.2.41'))


@pytest.mark.parametrize('boundary', ['active user', 'current read access', 'approval generation', 'refresh token', 'provider replacement'])
def test_native_requests_recheck_current_authorization(bind, monkeypatch, boundary):
    async def case():
        rig = AgentRig(bind)
        approval = {'user': 'userA', 'endpoint': 'frame', 'state': 'approved'}
        rig.hass.data['domosenso_frame']['grants'] = SimpleNamespace(records={'deviceA': approval})
        rig.connection.user.id = 'userA'
        auth_user = rig.connection.user
        current_refresh = SimpleNamespace(user=auth_user)

        async def find_user(user_id):
            return auth_user if user_id == auth_user.id else None

        rig.hass.auth = SimpleNamespace(
            async_get_user=find_user, async_get_refresh_token=lambda _: current_refresh,
        )
        rig.hass.http = SimpleNamespace(register_view=lambda _: None)
        transport = transport_module()
        monkeypatch.setattr(transport, 'register_view', lambda _hass: None)
        await rig.start()
        agent = rig.home_status.agent
        binding = transport.DeviceBinding('deviceA', 'userA', 'frame', approval=approval)
        token = agent.sessions.issue(binding, refresh_token_id='refresh-id', provider=rig.profile)['token']
        assert (await agent.authenticate_native(token)).user is auth_user
        if boundary == 'active user':
            auth_user.is_active = False
        elif boundary == 'current read access':
            rig.allowed = False
        elif boundary == 'approval generation':
            rig.hass.data['domosenso_frame']['grants'].records['deviceA'] = dict(approval)
        elif boundary == 'refresh token':
            current_refresh = None
        else:
            rig.hass.data[PROFILE] = Profile()
        with pytest.raises(ValueError):
            await agent.authenticate_native(token)

    asyncio.run(case())
