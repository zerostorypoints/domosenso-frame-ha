"""Exercise the silent CO₂ study in isolated HA 2026.9.2.

Run from the repository root:
  docker run --rm --network none -v "$PWD:/src:ro" --entrypoint python \
    ghcr.io/home-assistant/home-assistant:2026.9.2 /src/tests/co2_shadow_ha_smoke.py
"""

import asyncio
import argparse
import base64
from datetime import datetime, timedelta, timezone
import importlib
import json
import logging
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from aiohttp import ClientSession
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant import bootstrap, loader
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import HomeAssistant, callback

DOMAIN = 'domosenso_frame'
PROFILE_DOMAIN = 'domosenso_home_profile'
SENSOR = 'sensor.demo_co2'
TIMER = 'timer.demo_ventilation'
WINDOW = 'binary_sensor.room_window'
WEATHER = 'weather.fictional'
PM = 'sensor.fictional_workshop_pm'
LIGHT = 'light.fictional_room'
LUX = 'sensor.fictional_room_illuminance'
CALENDAR = 'calendar.school_returns'
PLANT_LUX, TRIAL_LUX, TRIAL_TEMP = 'sensor.plant_lux', 'sensor.trial_lux', 'sensor.trial_temp'
PLANT_AUDIT = {'profiles': {'plant.fictional_fern': {
    'species': 'Example fern', 'care': 'Bright filtered light', 'cold_limit_c': 15,
}}}
PLANT_TRIAL = {'label': 'Example plant', 'current_label': 'Kitchen', 'candidate_label': 'Living room',
               'current_lux': PLANT_LUX, 'candidate_lux': TRIAL_LUX, 'candidate_temperature': TRIAL_TEMP,
               'min_temperature_c': 15}
ATTRIBUTES = {'device_class': 'carbon_dioxide', 'unit_of_measurement': 'ppm'}
PORT = 18189


async def connect(client, hass, name, group):
    user = await hass.auth.async_create_user(name, group_ids=[group])
    refresh = await hass.auth.async_create_refresh_token(user, client_id='http://localhost/')
    socket = await client.ws_connect(f'http://127.0.0.1:{PORT}/api/websocket')
    assert (await socket.receive_json(timeout=5))['type'] == 'auth_required'
    await socket.send_json({'type': 'auth', 'access_token': hass.auth.async_create_access_token(refresh)})
    assert (await socket.receive_json(timeout=5))['type'] == 'auth_ok'
    return socket


async def smoke(hass, client, event_ends, home_status, home_agent, native_agent, lighting_advisor):
    admin = await connect(client, hass, 'Fictional administrator', 'system-admin')
    tablet = await connect(client, hass, 'Fictional tablet', 'system-users')
    other = await connect(client, hass, 'Fictional other endpoint tablet', 'system-users')
    sequence = 0

    async def request(socket, command, *, error=None, **fields):
        nonlocal sequence
        sequence += 1
        ident = sequence
        await socket.send_json({'id': ident, 'type': command, **fields})
        reply = await socket.receive_json(timeout=10)
        assert reply['id'] == ident, reply
        if error:
            assert not reply['success'] and reply['error']['code'] == error, reply
            return reply['error']
        assert reply['success'], reply
        return reply['result']

    async def frame(socket, command, **fields):
        return await request(socket, f'{DOMAIN}/{command}', **fields)

    async def pair(socket, endpoint):
        key = ec.generate_private_key(ec.SECP256R1())
        public = key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        challenge = await frame(socket, 'begin', endpoint=endpoint, name='Fictional tablet',
                                publicKey=base64.b64encode(public).decode())
        signature = key.sign(challenge['challenge'].encode(), ec.ECDSA(hashes.SHA256()))
        pending = await frame(socket, 'finish', signature=base64.b64encode(signature).decode())
        assert pending['state'] == 'pending'
        await frame(socket, 'co2_shadow_job', version=1, error='frame_denied')
        await frame(admin, 'approve', deviceId=pending['deviceId'], code=pending['code'])
        return pending['deviceId']

    profile = await frame(tablet, 'profile')
    endpoints = {row['id']: row for row in profile['endpoints']}
    assert endpoints['frame'].get('co2ShadowVersion') == 1, 'shadow capability missing'
    provider = hass.data.get(PROFILE_DOMAIN)
    if provider:
        assert endpoints['frame']['homeStatusContextVersion'] == 1
        if home_agent:
            assert endpoints['frame']['homeStatusAgentVersion'] == 1
            assert endpoints['frame']['homeStatusPlantAuditVersion'] == 1
            assert endpoints['frame']['homeStatusPlantAuditMapVersion'] == 1
            assert endpoints['frame']['homeStatusAgentTransportVersion'] == 1
            assert endpoints['frame']['homeStatusInsightsVersion'] == 1
            assert endpoints['frame'].get('homeStatusLightingVersion') == (1 if lighting_advisor else None)
            assert 'homeStatusAgentVersion' not in endpoints['other']
        assert 'homeStatusContextVersion' not in endpoints['other']
    else:
        assert 'homeStatusContextVersion' not in endpoints['frame']
    assert 'co2ShadowVersion' not in endpoints['other']
    if home_status:
        assert endpoints['frame'].get('homeStatusVersion') == 1, 'status capability missing'
        assert 'homeStatusVersion' not in endpoints['other']
        assert endpoints['frame']['homeStatusPlantTrialVersion'] == 1
        assert 'homeStatusPlantTrialVersion' not in endpoints['other']
        await frame(tablet, 'home_status_plant_trial', version=1, action='start', error='frame_denied')
        await frame(tablet, 'home_status_job', version=1, error='frame_denied')
        assert (await frame(tablet, 'home_status_snapshot', version=1, endpoint='frame'))['state'] == 'unavailable'
        await frame(tablet, 'home_status_snapshot', version=1, endpoint='other', error='frame_denied')
    else:
        assert 'homeStatusVersion' not in endpoints['frame']
    await frame(tablet, 'co2_shadow_job', version=1, error='frame_denied')
    device = await pair(tablet, 'frame')
    await pair(other, 'other')
    if home_status:
        await frame(other, 'home_status_plant_trial', version=1, action='read', error='frame_denied')
        assert (await frame(tablet, 'home_status_plant_trial', version=1, action='read'))['state'] == 'waiting'
        for entity, value, unit in [(PLANT_LUX, '150', 'lx'), (TRIAL_LUX, '260', 'lx'), (TRIAL_TEMP, '18', '°C')]:
            hass.states.async_set(entity, value, {'unit_of_measurement': unit})
        assert (await frame(tablet, 'home_status_plant_trial', version=1, action='read'))['state'] == 'ready'
        trials = await frame(tablet, 'home_status_plant_trial', version=1, action='start')
        assert trials['state'] == 'measuring'
        assert datetime.fromisoformat(trials['endsAt']) - datetime.fromisoformat(trials['startedAt']) == timedelta(hours=48)
        assert trials == await frame(tablet, 'home_status_plant_trial', version=1, action='start')
        print('PASS: scoped plant trial, live readiness, persistent start and fixed 48-hour window.')

    if provider:
        await request(tablet, PROFILE_DOMAIN + '/admin_get', version=1, error='unauthorized')
        assert (await frame(tablet, 'home_status', version=2))['context'] is None
        await frame(other, 'home_status', version=2, error='frame_denied')
        async with client.get(f'http://127.0.0.1:{PORT}/{PROFILE_DOMAIN}/editor.js') as reply:
            assert reply.status == 200 and 'domosenso-home-profile-editor' in await reply.text()
    assert (await frame(tablet, 'co2_shadow_job', version=1)) == {'job': None}

    timer_calls = []
    light_calls = []

    @callback
    def track_services(event):
        if event.data['domain'] == 'timer':
            timer_calls.append(event.data['service'])
        if event.data['domain'] == 'light':
            light_calls.append(event.data['service'])

    adapter = importlib.import_module('custom_components.domosenso_frame.co2_shadow_ha')
    runtime = hass.data[DOMAIN]['co2_shadow']
    slot_at = datetime.now(timezone.utc).replace(hour=14, minute=0, second=0, microsecond=0)
    return_at = slot_at + timedelta(minutes=45)
    if slot_at.weekday() >= 5:
        slot_at -= timedelta(days=slot_at.weekday() - 4)
        return_at = slot_at + timedelta(minutes=45)
    now = slot_at - timedelta(minutes=20)
    if provider:
        provider.clock = lambda: now

    async def report_ppm(ppm):
        hass.states.async_set(SENSOR, str(ppm), ATTRIBUTES, timestamp=now.timestamp())
        await hass.async_block_till_done()

    async def add_event(title, start, end):
        await hass.services.async_call('calendar', 'create_event', {
            'entity_id': CALENDAR, 'summary': title,
            'description': 'Fictional private event details',
            'start_date_time': start.isoformat(), 'end_date_time': end.isoformat(),
        }, blocking=True)

    cancel = hass.bus.async_listen(EVENT_CALL_SERVICE, track_services)
    try:
        # Advance only the adapter clock and feed actual HA state reports and Local Calendar events.
        with patch.object(adapter, 'dt_util', SimpleNamespace(utcnow=lambda: now)):
            if home_agent:
                school_version = 2 if native_agent else 1
                assert endpoints['frame']['homeStatusSchoolVersion'] == school_version
                assert 'homeStatusSchoolVersion' not in endpoints['other']
                original_now = now
                now += timedelta(days=14)
                start = now + timedelta(minutes=21)
                await add_event('Fictional school outing', start, start + timedelta(hours=1))
                await runtime.async_refresh_calendar()
                await frame(other, 'home_status_school', version=school_version, error='frame_denied')
                reminders = (await frame(tablet, 'home_status_school', version=school_version))['reminders']
                assert len(reminders) == 1
                assert reminders[0]['label'] == 'Example pupil' and reminders[0]['choice'] == 'regular'
                assert datetime.fromisoformat(reminders[0]['leaveAt']) == start - timedelta(minutes=17)
                now = original_now
                print('PASS: advertised school RPC returns a scheduled reminder over the paired WebSocket.')

            if event_ends:
                midday = return_at - timedelta(hours=4)
                await add_event('School A', midday - timedelta(hours=4), midday)
                await add_event('School A', return_at - timedelta(hours=2), return_at - timedelta(minutes=10))
                await add_event('School B', return_at - timedelta(hours=2), return_at)
                await add_event('School B unrelated', return_at, return_at + timedelta(hours=1))
                now = midday - timedelta(minutes=45)
                await runtime.async_refresh_calendar()
                assert runtime.return_times == [return_at], runtime.return_times
                assert adapter.selected_return(runtime.return_times, now) is None
                now = slot_at - timedelta(minutes=20)
            else:
                await add_event('Fictional private return event', return_at, return_at + timedelta(minutes=30))
            hass.states.async_set(WINDOW, 'off', timestamp=now.timestamp())
            if home_agent:
                await request(admin, PROFILE_DOMAIN + '/admin_save', version=1, revision=0, profile={
                    'sharing': True, 'members': [{'kind': 'adult', 'role': 'work_from_home',
                                                  'name': 'Fictional resident'}],
                })
                await runtime.async_refresh_calendar()
                await report_ppm(590)
                if native_agent:
                    url = f'http://127.0.0.1:{PORT}/api/{DOMAIN}/home_status_agent'
                    header = 'X-DomoSenso-Agent-Token'
                    await frame(other, 'home_status_agent_session', version=1, error='frame_denied')
                    previous = await frame(tablet, 'home_status_agent_session', version=1)
                    scope = await frame(tablet, 'home_status_agent_session', version=1)
                    assert scope['expiresIn'] == 86400 and len(scope['token']) == 43
                    assert previous['token'] != scope['token']
                    async with client.post(url, json={'version': 1, 'action': 'job'}) as reply:
                        assert reply.status == 401
                    async with client.post(url, json={'version': 1, 'action': 'job'},
                                           headers={header: previous['token']}) as reply:
                        assert reply.status == 401
                    async with client.get(f'http://127.0.0.1:{PORT}/api/states',
                                          headers={header: scope['token']}) as reply:
                        assert reply.status == 401
                    async with client.post(url, json={'version': 1, 'action': 'call_service'},
                                           headers={header: scope['token'], 'Origin': 'https://fictional.invalid'}) as reply:
                        assert reply.status == 400 and 'Access-Control-Allow-Origin' not in reply.headers
                    for body, response in (
                        ('{"version":1,"action":"job","action":"result"}', 400),
                        ('{"version":1,"payload":"' + 'x' * 1024 + '"}', 413),
                    ):
                        async with client.post(url, data=body, headers={
                            header: scope['token'], 'Content-Type': 'application/json',
                        }) as reply:
                            assert reply.status == response, reply.status

                    async def native_request(token, action, status=200, **fields):
                        async with client.post(url, json={'action': action, 'version': 1, **fields},
                                               headers={header: token}) as reply:
                            assert reply.status == status, (reply.status, await reply.text())
                            if status == 200:
                                assert reply.headers['Cache-Control'] == 'no-store'
                                assert 'Access-Control-Allow-Origin' not in reply.headers
                                return await reply.json()

                    await request(admin, 'lovelace/dashboards/create', url_path='floorplan',
                                  title='Fictional floor plan', show_in_sidebar=True,
                                  require_admin=False, allow_single_word=True)
                    floor = {'floor_id': 'first', 'rooms': [
                        {'area_id': 'hall', 'polygon': [[0, 0], [5, 0], [5, 7], [0, 7]]}], 'points': [
                        {'entity_id': 'plant.fictional_fern', 'placed': True, 'x': 2, 'y': 4}]}
                    await request(admin, 'lovelace/config/save', url_path='floorplan', config={
                        'views': [{'cards': [{'type': 'custom:floorplan-card', 'plan': {'floors': [floor]}}]}]})
                    audit_soil = 'sensor.plant_soil'
                    hass.states.async_set(audit_soil, '25', {'unit_of_measurement': '%'})
                    hass.states.async_set('plant.fictional_fern', 'ok', {
                        'friendly_name': 'Fictional fern', 'domosenso_plant': True, 'domosenso_room': 'Fictional hall',
                        'entity_picture': '/local/plants/fern.jpg',
                        'sensors': {'brightness': PLANT_LUX, 'temperature': TRIAL_TEMP, 'moisture': audit_soil},
                    })
                    await frame(other, 'home_status_plant_audit', version=1, error='frame_denied')
                    assert await native_request(scope['token'], 'plant_job') == {'job': None}
                    for _ in range(50):
                        await asyncio.sleep(.05)
                        plant_job = (await native_request(scope['token'], 'plant_job'))['job']
                        if plant_job:
                            break
                    assert plant_job and plant_job['plant']['species'] == 'Example fern'
                    assert plant_job['options'] == [{'code': 'unavailable', 'site': None}]
                    await native_request(scope['token'], 'plant_result', status=409, jobId=plant_job['id'], pick='keep')
                    assert (await native_request(scope['token'], 'plant_result', jobId=plant_job['id'],
                                                 pick='unavailable'))['recorded']
                    plant_report = await frame(tablet, 'home_status_plant_audit', version=1)
                    assert plant_report['done'] == plant_report['total'] == 1
                    assert plant_report['rows'][0]['action'] == 'unavailable'
                    assert datetime.fromisoformat(plant_report['nextAt']) - datetime.fromisoformat(plant_report['at']) == timedelta(days=1)
                    assert '_plant' not in plant_report['rows'][0]
                    await frame(other, 'home_status_plant_audit', version=3, error='frame_denied')
                    map_report = await frame(tablet, 'home_status_plant_audit', version=3)
                    assert map_report['at'] == plant_report['at'] and map_report['floors'][0]['id'] == 'first'
                    assert map_report['rows'][0]['marker']['photo'] == '/local/plants/fern.jpg'
                    assert map_report['rows'][0]['marker']['point'] == {'floor': 'first', 'x': 2, 'y': 4}
                    assert await native_request(scope['token'], 'plant_job') == {'job': None}
                    print('PASS: paired plant map, local photo, placed marker and cross-endpoint denial.')
                    print('PASS: native plant audit lease, whole inventory, grounded choice, persistence and daily due time.')

                    comparison = {'withProfile': {'decision': 'wait', 'reasons': []},
                                  'withoutProfile': {'decision': 'skip', 'reasons': []}, 'screenOn': False}
                    first = (await native_request(scope['token'], 'job'))['job']
                    assert first['context']['adults'] == 1 and first['facts']['ppm'] == 590
                    stranger = await connect(client, hass, 'Fictional other device', 'system-users')
                    await pair(stranger, 'frame')
                    stranger_scope = await frame(stranger, 'home_status_agent_session', version=1)
                    await native_request(stranger_scope['token'], 'result', status=409,
                                         jobId=first['id'], **comparison)
                    assert await native_request(scope['token'], 'result', jobId=first['id'], **comparison) == {
                        'recorded': True,
                    }
                    await native_request(scope['token'], 'result', status=409, jobId=first['id'], **comparison)
                    now += timedelta(minutes=5)
                    await runtime.async_refresh_calendar()
                    await report_ppm(980)
                    now += timedelta(seconds=30)
                    await report_ppm(980)
                    hass.states.async_set(WEATHER, 'rainy', {'temperature': 41, 'temperature_unit': '°F',
                                                              'humidity': 82}, timestamp=now.timestamp())
                    hass.states.async_set(PM, '13.2', {'unit_of_measurement': 'ug/m3'}, timestamp=now.timestamp())
                    hass.states.async_set(WINDOW, 'off', {'friendly_name': 'Fictional winter room'},
                                          timestamp=now.timestamp())
                    await hass.async_block_till_done()
                    fresh = (await native_request(scope['token'], 'job', version=2))['job']
                    assert fresh['weather'] == {'temperatureC': 5.0, 'humidityPercent': 82.0, 'condition': 'rainy',
                                                'observedAt': now.isoformat()}
                    show = {'decision': 'show', 'reasons': ['near_threshold', 'wet_weather']}
                    await native_request(scope['token'], 'result', status=400, jobId=fresh['id'],
                                         **(comparison | {'withProfile': show}))
                    assert await native_request(scope['token'], 'result', version=2, jobId=fresh['id'],
                                                **(comparison | {'withProfile': show})) == {'recorded': True}
                    visible = await frame(tablet, 'home_status', version=2)
                    assert visible['recommendation']['id'] == fresh['id']
                    assert visible['recommendation']['reasons'] == ['near_threshold']
                    assert 'insight' not in visible
                    extended = await frame(tablet, 'home_status', version=3)
                    assert extended['insight'] == show | {'at': now.isoformat()}
                    assert extended['windowLabel'] == 'Fictional winter room'
                    assert extended['pm25'] == {'value': 13.2, 'unit': 'µg/m³', 'label': 'Fictional workshop',
                                                'observedAt': now.isoformat()}
                    assert extended['trend'][-1]['ppm'] == 980 and extended['nextCheckAt']
                    hidden = await frame(stranger, 'home_status', version=3)
                    assert hidden['recommendation'] is None and hidden['insight'] is None
                    feedback = {'version': 3, 'recommendationId': fresh['id'], 'action': 'defer'}
                    await frame(stranger, 'home_status_feedback', **feedback, error='frame_denied')
                    assert (await frame(tablet, 'home_status_feedback', **feedback))['state'] == 'deferred'
                    report = await frame(admin, 'home_status_agent_report', version=1, endpoint='frame')
                    assert [row['id'] for row in report['rows']] == [fresh['id'], first['id']]
                    assert all(row['screenOn'] is False for row in report['rows'])
                    assert all(row['baselineDecision'] == 'skip' for row in report['rows'])
                    assert report['rows'][0]['weather'] == fresh['weather'] and 'weather' not in report['rows'][1]
                    if lighting_advisor:
                        await frame(other, 'home_status_lighting_job', version=1, error='frame_denied')
                        assert 'lighting' not in extended
                        hass.states.async_set(LIGHT, 'off', timestamp=now.timestamp())
                        now += timedelta(seconds=59)
                        hass.states.async_set(LUX, '260', {'unit_of_measurement': 'lx'}, timestamp=now.timestamp())
                        await hass.async_block_till_done()
                        initial = await frame(tablet, 'home_status', version=4)
                        assert initial['lighting'] == {'label': 'Fictional lamp', 'lampOn': False,
                                                       'presence': 'unknown', 'unlitLux': None, 'recommendation': None}
                        now += timedelta(seconds=1)
                        hass.states.async_set(LUX, '260', {'unit_of_measurement': 'lx'}, timestamp=now.timestamp())
                        await hass.async_block_till_done()
                        now += timedelta(seconds=1)
                        hass.states.async_set(LIGHT, 'on', timestamp=now.timestamp())
                        hass.states.async_set(LUX, '850', {'unit_of_measurement': 'lx'}, timestamp=now.timestamp())
                        task = (await native_request(scope['token'], 'lighting_job'))['job']
                        assert task['facts'] == {'lampOnMinutes': 0, 'emptyMinutes': None,
                                                 'unlitLux': 260, 'unlitAgeMinutes': 0}
                        assert task['reasons'] == ['recent_unlit_lux']
                        light_result = {'jobId': task['id'], 'decision': 'show', 'reason': 'recent_unlit_lux'}
                        await native_request(stranger_scope['token'], 'lighting_result', status=409, **light_result)
                        await native_request(scope['token'], 'lighting_result', status=409,
                                             **(light_result | {'reason': 'room_empty'}))
                        assert await native_request(scope['token'], 'lighting_result', **light_result) == {'recorded': True}
                        assert await native_request(scope['token'], 'lighting_job') == {'job': None}
                        assert (await frame(tablet, 'home_status', version=4))['lighting']['recommendation'] == {
                            'at': now.isoformat(), 'reason': 'recent_unlit_lux',
                        }
                        assert (await frame(stranger, 'home_status', version=4))['lighting']['recommendation'] is None
                        now += timedelta(seconds=1)
                        hass.states.async_set(LIGHT, 'off', timestamp=now.timestamp())
                        assert (await frame(tablet, 'home_status', version=4))['lighting']['recommendation'] is None
                        assert light_calls == []
                    else:
                        assert (await frame(tablet, 'home_status', version=4))['lighting'] is None
                    await frame(admin, 'revoke', deviceId=device)
                    await native_request(scope['token'], 'job', status=401)
                    if lighting_advisor:
                        await native_request(scope['token'], 'lighting_job', status=401)
                    await stranger.close()
                    return

                first = (await frame(tablet, 'home_status_agent_job', version=1))['job']
                assert first['trigger'] == 'interval' and first['window'] == 'closed'
                assert first['facts']['ppm'] == 590 and first['facts']['change20mPpm'] is None
                assert first['context']['adults'] == 1
                assert 'Fictional' not in json.dumps(first)
                await frame(other, 'home_status_agent_job', version=1, error='frame_denied')
                assert (await frame(tablet, 'home_status_job', version=2)) == {'job': None}
                await frame(tablet, 'home_status_agent_report', version=1, endpoint='frame', error='frame_denied')

                choices = {'version': 1, 'withProfile': {'decision': 'wait', 'reasons': []},
                           'withoutProfile': {'decision': 'skip', 'reasons': []}, 'screenOn': False}
                first_choice = choices | {'jobId': first['id']}
                assert await frame(tablet, 'home_status_agent_result', **first_choice) == {'recorded': True}
                await frame(tablet, 'home_status_agent_result', **first_choice, error='frame_denied')
                now += timedelta(minutes=4)
                await runtime.async_refresh_calendar()
                await report_ppm(601)
                assert (await frame(tablet, 'home_status_agent_job', version=1)) == {'job': None}
                now += timedelta(minutes=1)
                await report_ppm(599)
                second = (await frame(tablet, 'home_status_agent_job', version=1))['job']
                assert second['trigger'] == 'interval', second
                now += timedelta(seconds=10)
                hass.states.async_set(WINDOW, 'on', timestamp=now.timestamp())
                await hass.async_block_till_done()
                third = (await frame(tablet, 'home_status_agent_job', version=1))['job']
                assert third['trigger'] == 'window_change' and third['window'] == 'tilted', third
                await frame(tablet, 'home_status_agent_result', **(choices | {'jobId': second['id']}),
                            error='frame_denied')
                assert await frame(tablet, 'home_status_agent_result', **(choices | {'jobId': third['id']})) == {
                    'recorded': True,
                }
                now += timedelta(minutes=1)
                await report_ppm(955)
                hass.states.async_set(WINDOW, 'off', timestamp=now.timestamp())
                await hass.async_block_till_done()
                closed = (await frame(tablet, 'home_status_agent_job', version=1))['job']
                assert closed['trigger'] == 'window_change', closed
                show = {'decision': 'show', 'reasons': ['near_threshold']}
                new_choices = choices | {'jobId': closed['id'], 'withProfile': show, 'screenOn': True}
                assert await frame(tablet, 'home_status_agent_result', **new_choices) == {'recorded': True}
                snapshot = await frame(tablet, 'home_status', version=2)
                assert snapshot['recommendation']['id'] == closed['id'], snapshot
                report = await frame(admin, 'home_status_agent_report', version=1, endpoint='frame')
                assert report['enabled'] and [r['id'] for r in report['rows']] == [
                    closed['id'], third['id'], first['id'],
                ], report
                assert [r['screenOn'] for r in report['rows']] == [True, False, False]
                assert all('context' not in r for r in report['rows'])
                path = Path(hass.config.path('.storage', DOMAIN + '_home_status_agent'))
                saved = await asyncio.to_thread(lambda: json.loads(path.read_text()))
                assert saved['data']['rows'] == list(reversed(report['rows']))
                assert not timer_calls, timer_calls
                return

            for offset in range(-20, 0, 5):
                now = slot_at + timedelta(minutes=offset)
                await report_ppm(840 + (offset + 20) * 6)

            now = slot_at - timedelta(minutes=1)
            await runtime.async_refresh_calendar()
            now = slot_at
            await report_ppm(960)
            job = (await frame(tablet, 'co2_shadow_job', version=1))['job']
            assert job and set(job) == {'id', 'facts'}, job
            assert job['facts'] == {
                'minutesToReturn': 45, 'ppm': 960, 'change20mPpm': 120, 'thresholdPpm': 1000,
                'windowClosedMinutes': 20, 'comparableDays': 0, 'highDays': 0,
            }, job
            await frame(other, 'co2_shadow_job', version=1, error='frame_denied')
            choice = {'version': 1, 'jobId': job['id'], 'decision': 'show', 'reasons': ['rising']}
            await frame(other, 'co2_shadow_result', error='frame_denied', **choice)
            await frame(tablet, 'co2_shadow_result', error='frame_denied', **(choice | {'reasons': ['history']}))
            assert (await frame(tablet, 'co2_shadow_result', **choice)) == {'recorded': True}
            await frame(tablet, 'co2_shadow_result', error='frame_denied', **choice)
            assert (await frame(tablet, 'co2_shadow_job', version=1)) == {'job': None}

            if home_status:
                status_job = (await frame(tablet, 'home_status_job', version=1))['job']
                assert status_job['facts']['ppm'] == 960
                assert status_job['facts']['lastVentilationDropPpm'] is None
                choice = {'version': 1, 'jobId': status_job['id'], 'decision': 'show',
                          'reasons': ['rising'], 'remember': True}
                await frame(other, 'home_status_result', error='frame_denied', **choice)
                assert (await frame(tablet, 'home_status_result', **choice)) == {'recorded': True}
                result = await frame(tablet, 'home_status', version=1)
                assert result['state'] == 'suggestion'
                assert result['recommendation']['id'] == status_job['id']
                unpaired = await connect(client, hass, 'Fictional browser', 'system-users')
                assert (await frame(unpaired, 'home_status_snapshot', version=1, endpoint='frame')) == result
                feedback = {'version': 1, 'recommendationId': status_job['id'], 'action': 'defer'}
                await frame(unpaired, 'home_status_feedback', error='frame_denied', **feedback)
                assert (await frame(tablet, 'home_status_feedback', **feedback))['state'] == 'deferred'
                await unpaired.close()

            for offset in range(1, 106):
                now = slot_at + timedelta(minutes=offset)
                await report_ppm(960 if offset < 35 else 1040)
                if offset % 2 == 1:
                    await runtime.async_refresh_calendar()
                if offset in (15, 30):
                    next_job = (await frame(tablet, 'co2_shadow_job', version=1))['job']
                    assert next_job and next_job['facts']['minutesToReturn'] == 45 - offset, (offset, next_job)
                    assert (await frame(tablet, 'co2_shadow_result', version=1, jobId=next_job['id'],
                                        decision='wait', reasons=[])) == {'recorded': True}

            assert (await frame(tablet, 'co2_snapshot', version=1, endpoint='frame')) == {
                'version': 1, 'proposal': None,
            }
            await frame(tablet, 'co2_decide', version=1, endpoint='frame', proposalId=job['id'],
                        choice='start', error='unknown_command')
            assert hass.states.get(TIMER).state == 'idle'
            assert not timer_calls, timer_calls

            service = {'domain': DOMAIN, 'service': 'co2_shadow_report', 'return_response': True}
            denial = await request(tablet, 'call_service', error='home_assistant_error', **service)
            assert denial['message'] == 'Unauthorized', denial
            report = (await request(admin, 'call_service', **service))['response']
            assert report == {
                'episodes': {'total': 1, 'incomplete': 0, 'intervened': 0, 'missing_model': 0, 'comparable': 1},
                'arms': {
                    'A': {'early': 0, 'late': 1, 'missed': 0, 'unnecessary': 0},
                    'B': {'early': 1, 'late': 0, 'missed': 0, 'unnecessary': 0},
                    'C': {'early': 1, 'late': 0, 'missed': 0, 'unnecessary': 0},
                },
                'advance': False,
            }, report

            if home_status:
                version = 2 if provider else 1
                phase = 'school_return'
                if provider:
                    profile = await request(admin, PROFILE_DOMAIN + '/admin_save', version=1, revision=0, profile={
                        'sharing': True,
                        'members': [
                            {'kind': 'adult', 'role': 'work_from_home', 'name': 'Fictional resident'},
                            {'kind': 'school_age', 'role': 'other'},
                        ],
                        'daytimeHome': 'usually_someone',
                        'morningComfort': 'warmer',
                        'usualTimes': {phase: (now + timedelta(minutes=40)).astimezone(
                            ZoneInfo(hass.config.time_zone),
                        ).strftime('%H:%M')},
                    })
                    assert profile['preview']['phase'] == phase
                    # Two prior measured days leave the new runtime measurement as the third.
                    for day in (2, 1):
                        observed = now - timedelta(days=day)
                        assert await provider.async_record_outcome(
                            runtime.identity, {'at': observed.isoformat(), 'dropPpm': 180, 'minutes': 15}, phase, now,
                        )
                job = (await frame(tablet, 'home_status_job', version=version))['job']
                assert job and job['facts']['ppm'] == 1040, job
                choice = {'version': version, 'jobId': job['id'], 'decision': 'show',
                          'reasons': ['near_threshold'], 'remember': True}
                if provider:
                    assert set(job) == {'id', 'facts', 'context'}
                    context = job['context']
                    assert context['phase'] == phase and context['candidate'] is None, context
                    assert context['adults'] == context['schoolAgeChildren'] == context['workFromHome'] == 1, context
                    assert 'Fictional' not in json.dumps(context)
                    await frame(tablet, 'home_status_result', error='frame_denied',
                                **(choice | {'observation': 'recurring_ventilation'}))
                    choice['observation'] = None
                await frame(tablet, 'home_status_result', **choice)
                now += timedelta(minutes=1)
                await report_ppm(1050)
                hass.states.async_set(WINDOW, 'on', timestamp=now.timestamp())
                await hass.async_block_till_done()
                aired = await frame(tablet, 'home_status', version=version)
                assert aired['state'] == 'ventilating' and aired['recommendation'] is None
                assert aired['feedbackId'] == job['id']
                if provider:
                    browser = await frame(admin, 'home_status_snapshot', version=1, endpoint='frame')
                    assert 'context' not in browser and browser['feedbackId'] is None
                feedback = {'version': version, 'recommendationId': job['id'], 'action': 'ventilated'}
                await frame(other, 'home_status_feedback', error='frame_denied', **feedback)
                assert (await frame(tablet, 'home_status_feedback', **feedback))['trackingVentilation']
                for offset in range(1, 16):
                    now += timedelta(minutes=1)
                    await report_ppm(1050 - offset * 12)
                    if offset % 2 == 1:
                        await runtime.async_refresh_calendar()
                snapshot = await frame(tablet, 'home_status', version=version)
                assert snapshot['lastVentilation'] == {
                    'at': now.isoformat(), 'dropPpm': 180, 'minutes': 15,
                }, snapshot
                if provider:
                    expected_candidate = {'comparableDays': 3, 'medianDropPpm': 180}
                    assert snapshot['context']['candidate'] == expected_candidate, snapshot
                    now += timedelta(minutes=1)
                    await report_ppm(1050)
                    hass.states.async_set(WINDOW, 'off', timestamp=now.timestamp())
                    await hass.async_block_till_done()
                    job = (await frame(tablet, 'home_status_job', version=2))['job']
                    assert job['context']['candidate'] == expected_candidate
                    choice = {'version': 2, 'jobId': job['id'], 'decision': 'show', 'reasons': ['near_threshold'],
                              'remember': False, 'observation': 'recurring_ventilation'}
                    assert await frame(tablet, 'home_status_result', **choice) == {'recorded': True}
                    await frame(tablet, 'home_status_result', error='frame_denied', **choice)
                    profile = await request(admin, PROFILE_DOMAIN + '/admin_get', version=1)
                    pending = [row for row in profile['activity'] if row['state'] == 'pending']
                    assert len(pending) == 1 and len(pending[0]['evidenceIds']) == 3, pending
                    await request(admin, PROFILE_DOMAIN + '/admin_review', version=1, revision=profile['revision'],
                                  patternId=pending[0]['id'], decision='confirmed')
                    confirmed = await frame(tablet, 'home_status', version=2)
                    assert confirmed['context']['confirmedPattern'] == expected_candidate
                # Wait for the real HA Store's debounced write.
                await asyncio.sleep(1.2)
                path = Path(hass.config.path('.storage', DOMAIN + '_home_status'))
                saved = await asyncio.to_thread(lambda: json.loads(path.read_text()))
                assert saved['data']['outcomes'][0]['dropPpm'] == 180
                assert 'Fictional private' not in json.dumps(saved)

    finally:
        cancel()


async def main(event_ends, home_status, home_profile, home_agent, native_agent, lighting_advisor):
    logging.basicConfig(level=logging.WARNING)
    source = Path(__file__).resolve().parents[1] / 'custom_components'
    with tempfile.TemporaryDirectory(prefix='frame-co2-shadow-ha-') as directory:
        components = Path(directory) / 'custom_components'
        shutil.copytree(source, components)
        if home_profile:
            shutil.copytree(home_profile, components / PROFILE_DOMAIN)
        hass = HomeAssistant(directory)
        loader.async_setup(hass)
        hass.config.skip_pip = True
        config = {
            'homeassistant': {'name': 'Fictional ventilation lab', 'time_zone': 'Europe/Zurich'},
            **({PROFILE_DOMAIN: {}} if home_profile else {}),
            **({'recorder': {}} if home_status else {}),
            **({'lovelace': {}} if native_agent else {}),
            'http': {'server_host': '127.0.0.1', 'server_port': PORT},
            'timer': {'demo_ventilation': {'name': 'Demo ventilation', 'duration': 3, 'restore': True}},
            DOMAIN: {'endpoints': [{
                'id': 'frame', 'name': 'Fictional frame', 'dashboard': '/dashboard-demo/main',
                **({'display': {'weather': WEATHER},
                    'air': [{'entity': PM, 'metric': 'pm2_5', 'label': 'Fictional workshop'}]} if native_agent else {}),
                'timers': {'writeEnabled': True, 'items': [{'entity': TIMER, 'label': 'Demo ventilation',
                                                            'alarmDeviceId': None}]},
                'co2_proposal': {'sensor': SENSOR, 'timer': TIMER, 'label': 'Fictional room',
                    'threshold_ppm': 1000, 'hold_seconds': 60, 'max_age_seconds': 300,
                    'shadow_study': {'calendar': CALENDAR, 'window': WINDOW,
                                     **({'home_status': True, 'plant_trial': PLANT_TRIAL} if home_status else {}),
                                     **({'home_status_agent': True, 'plant_audit': PLANT_AUDIT,
                                         'school_departures': {'Fictional school outing': {
                                             'label': 'Example pupil', 'mode': 'bike', 'minutes': 17}},
                                         'school_forecast': native_agent} if home_agent else {}),
                                     **({'lighting_advisor': {'label': 'Fictional lamp', 'light': LIGHT,
                                                              'illuminance': LUX}} if lighting_advisor else {}),
                                     **({'event_end_titles': ['School A', 'School B']} if event_ends else {})}},
            }, {'id': 'other', 'name': 'Fictional other frame', 'dashboard': '/dashboard-demo/other'}]},
        }
        try:
            assert await bootstrap.async_from_config_dict(config, hass)
            await hass.async_start()
            entry = await hass.config_entries.flow.async_init('local_calendar', context={'source': 'user'},
                                                              data={'calendar_name': 'School returns'})
            assert entry['type'] == 'create_entry', entry
            await hass.async_block_till_done()
            assert hass.states.get(CALENDAR) is not None, 'Local Calendar setup'
            async with ClientSession() as client:
                await smoke(hass, client, event_ends, home_status, home_agent, native_agent, lighting_advisor)
        finally:
            await hass.async_stop()
    if native_agent:
        if lighting_advisor:
            print('PASS: real HA lamp-off lux reports, paired lighting advice, expiry on lamp off and zero light calls.')
        print('PASS: paired native agent v1/v2, weather grounding, baseline comparison, and scoped Home Status v3.')
        return
    if home_agent:
        print('PASS: paired agent, low CO₂ cadence, reanalysis after opening, fresh offer and durable admin report.')
        return
    print('PASS: real Calendar and HA state reports, approved pairing, one result per slot, silent operation, and admin aggregates.')
    if home_profile:
        print('PASS: Home Profile editor asset, paired-only context, measured evidence, and administrator pattern confirmation.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--event-ends', action='store_true', help='Use the last matching event end of each day.')
    parser.add_argument('--home-status', action='store_true', help='Exercise the opt-in status workflow.')
    parser.add_argument('--home-profile', type=Path, help='Path to the optional Home Profile HA component.')
    parser.add_argument('--home-agent', action='store_true', help='Exercise the scheduled agent workflow.')
    parser.add_argument('--native-agent', action='store_true', help='Verify the native agent HTTP transport.')
    parser.add_argument('--lighting-advisor', action='store_true', help='Verify non-actuating paired lighting advice.')
    args = parser.parse_args()
    if args.lighting_advisor:
        args.native_agent = True
    if args.native_agent:
        args.home_agent = True
    if args.home_agent and not args.home_profile:
        parser.error('--home-agent requires --home-profile')
    asyncio.run(main(args.event_ends, args.home_status or args.home_profile is not None,
                     args.home_profile, args.home_agent, args.native_agent, args.lighting_advisor))
