"""Run a fictional CO₂ proposal through a fresh HA 2026.9.2 and real WebSockets."""

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

from aiohttp import ClientSession
from homeassistant import bootstrap, loader
from homeassistant.auth.const import GROUP_ID_READ_ONLY
from homeassistant.core import HomeAssistant

SENSOR = 'sensor.demo_co2'
TIMER = 'timer.demo_ventilation'
ATTRIBUTES = {'device_class': 'carbon_dioxide', 'unit_of_measurement': 'ppm'}
PORT = 18189


async def connect(client, hass, name, group):
    user = await hass.auth.async_create_user(name, group_ids=[group])
    refresh = await hass.auth.async_create_refresh_token(user, client_id='http://localhost/')
    token = hass.auth.async_create_access_token(refresh)
    ws = await client.ws_connect(f'http://127.0.0.1:{PORT}/api/websocket')
    assert (await ws.receive_json(timeout=5))['type'] == 'auth_required'
    await ws.send_json({'type': 'auth', 'access_token': token})
    assert (await ws.receive_json(timeout=5))['type'] == 'auth_ok'
    return ws


async def request(ws, ident, name, *, allowed=True, **fields):
    await ws.send_json({'id': ident, 'type': f'domosenso_frame/co2_{name}',
        'version': 1, 'endpoint': 'frame', **fields})
    result = await ws.receive_json(timeout=10)
    assert result['id'] == ident and result['success'] is allowed, result
    return result['result']['proposal'] if allowed else result['error']['code']


async def smoke(hass, client):
    kitchen = await connect(client, hass, 'Fictional kitchen panel', 'system-users')
    browser = await connect(client, hass, 'Fictional browser', 'system-users')
    reader = await connect(client, hass, 'Fictional reader', GROUP_ID_READ_ONLY)
    try:
        hass.states.async_set(SENSOR, '1270', ATTRIBUTES)
        assert await request(kitchen, 1, 'snapshot') is None
        await asyncio.sleep(1.1)
        # The provider reports the same ppm twice. This is still a fresh report.
        hass.states.async_set(SENSOR, '1270', ATTRIBUTES)
        await hass.async_block_till_done()
        offered = await request(kitchen, 2, 'snapshot')
        assert offered['state'] == 'offered' and offered['canStart']
        assert (await request(browser, 1, 'snapshot'))['id'] == offered['id']
        assert (await request(reader, 1, 'snapshot'))['canDecide'] is False
        decision = {'choice': 'start', 'proposalId': offered['id']}
        assert await request(reader, 2, 'decide', allowed=False, **decision) == 'frame_denied'
        assert hass.states.get(TIMER).state == 'idle'
        results = await asyncio.gather(request(kitchen, 3, 'decide', **decision),
                                       request(browser, 2, 'decide', **decision))
        assert all(reply['state'] == 'timing' and reply['id'] == offered['id'] for reply in results)
        engine = hass.data['domosenso_frame']['timers']
        assert len(engine.data['requests']) == 1
        assert hass.states.get(TIMER).state == 'active'
        async with asyncio.timeout(12):
            while hass.states.get(TIMER).state != 'idle':
                await asyncio.sleep(0.1)
        await hass.async_block_till_done()
        hass.states.async_set(SENSOR, '880', ATTRIBUTES)
        await hass.async_block_till_done()
        measured = await request(kitchen, 4, 'snapshot')
        assert (measured['outcome'], measured['before'], measured['after']) == ('observed', 1270, 880)
        print('PASS: ordinary and read-only HA users, quiet offer, one shared timer start and a fresh result.')
    finally:
        await asyncio.gather(kitchen.close(), browser.close(), reader.close())


async def main():
    logging.basicConfig(level=logging.WARNING)
    source = Path(__file__).parents[1] / 'custom_components'
    with tempfile.TemporaryDirectory(prefix='frame-co2-ha-') as directory:
        shutil.copytree(source, Path(directory) / 'custom_components')
        hass = HomeAssistant(directory)
        loader.async_setup(hass)
        hass.config.skip_pip = True
        config = {
            'homeassistant': {'name': 'Fictional ventilation lab', 'time_zone': 'UTC'},
            'http': {'server_host': '127.0.0.1', 'server_port': PORT},
            'timer': {'demo_ventilation': {'name': 'Demo ventilation', 'duration': 3, 'restore': True}},
            'domosenso_frame': {'endpoints': [{
                'id': 'frame', 'name': 'Fictional frame', 'dashboard': '/dashboard-demo/demo',
                'timers': {'writeEnabled': True, 'items': [{'entity': TIMER, 'label': 'Demo ventilation', 'alarmDeviceId': None}]},
                'co2_proposal': {'sensor': SENSOR, 'timer': TIMER, 'label': 'Fictional room',
                    'threshold_ppm': 1000, 'hold_seconds': 1, 'max_age_seconds': 10, 'duration_seconds': 3},
            }]},
        }
        try:
            assert await bootstrap.async_from_config_dict(config, hass)
            await hass.async_start()
            await hass.async_block_till_done()
            assert hass.data['domosenso_frame'].get('co2_close'), 'pilot registration'
            async with ClientSession() as client:
                await smoke(hass, client)
        finally:
            await hass.async_stop()


if __name__ == '__main__':
    asyncio.run(main())
