"""Bind the opt-in silent CO₂ study to HA events, pairing and private storage."""

import asyncio
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.core import SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_state_change_event, async_track_state_report_event, async_track_time_interval,
)
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .co2_proposal import DOMAIN, co2_sample
from .co2_shadow import DECISIONS, REASONS, ShadowStudy, return_schedule, selected_return, study_identity
from .co2_shadow_score import score
from .home_status_agent_transport import DeviceBinding


REPORT = 'co2_shadow_report'
UNAVAILABLE = ('unknown', 'unavailable')


class Runtime:
    def __init__(self, hass, endpoint, store, study, identity):
        self.hass = hass
        self.endpoint = endpoint
        self.config = endpoint['co2_proposal']
        self.settings = self.config['shadow_study']
        self.store = store
        self.identity = identity
        self.study = study
        self.return_times = []
        self.calendar_until = None
        self.refreshing = False
        self.closed = False
        self.cancels = []
        self.home_status = None

    def window_position(self):
        state = self.hass.states.get(self.settings['window'])
        if not state or state.state in UNAVAILABLE or state.attributes.get('restored'):
            return None
        positions = {'closed': self.settings['closed_state'], 'tilted': self.settings['tilted_state']}
        if 'open_state' in self.settings:
            positions['open'] = self.settings['open_state']
        return next((position for position, value in positions.items() if state.state == value), None)

    @callback
    def tick(self, _event=None):
        if self.closed:
            return
        now = dt_util.utcnow()
        current = self.study.episodes[-1] if self.study.episodes else None
        sample = co2_sample(self.hass.states.get(self.config['sensor']), now, self.study.max_age)
        calendar_fresh = bool(self.calendar_until and now < self.calendar_until)
        return_at = selected_return(self.return_times, now) if calendar_fresh else None
        window = self.window_position()
        self.study.observe(now, sample, window, return_at)
        if self.home_status:
            self.home_status.observe(now, sample, self.study.trend(), window, return_at, calendar_fresh)
        if self.study.episodes and current is not self.study.episodes[-1]:
            self.store.async_delay_save(self.saved, 5)
        return now

    @callback
    def capture_lighting(self, _event):
        if not self.closed:
            self.home_status.observe_lighting(dt_util.utcnow())

    @callback
    def saved(self):
        return {'identity': self.identity, 'episodes': self.study.episodes}

    def calendar_range(self, now):
        start, end = now - timedelta(minutes=65), now + timedelta(minutes=55)
        if not self.settings.get('event_end_titles') and not self.settings.get('school_departures'):
            return start, end
        # Compare all endings on each relevant local date, including later blocks.
        tz = self.study.tz
        first_day = start.astimezone(tz).date()
        following_day = end.astimezone(tz).date() + timedelta(days=1)
        return datetime.combine(first_day, time.min, tz), datetime.combine(following_day, time.min, tz)

    async def async_refresh_calendar(self, _now=None):
        if self.closed or self.refreshing:
            return
        self.refreshing = True
        before = dt_util.utcnow()
        calendar = self.settings['calendar']
        start, end = self.calendar_range(before)
        try:
            async with asyncio.timeout(10):
                response = await self.hass.services.async_call('calendar', 'get_events', {
                    'entity_id': calendar, 'start_date_time': start.isoformat(),
                    'end_date_time': end.isoformat(),
                }, blocking=True, return_response=True)
            events = response[calendar]['events']
            if isinstance(events, list) and not self.closed:
                self.return_times = return_schedule(events, self.study.tz, self.settings.get('event_end_titles', ()))
                self.calendar_until = before + timedelta(minutes=3)
                if self.home_status and self.home_status.school is not None:
                    self.home_status.school.observe(events, self.calendar_until)
                self.tick()
                if self.home_status and self.home_status.school_forecast and self.home_status.school.eligible(before, 2):
                    await self.home_status.refresh_school_forecast(before)
        except (HomeAssistantError, TimeoutError, TypeError, KeyError):
            # Keep a short last-known schedule across temporary provider failures.
            pass
        finally:
            self.refreshing = False

    async def async_close(self):
        self.closed = True
        for cancel in self.cancels:
            cancel()
        self.hass.services.async_remove(DOMAIN, REPORT)
        if self.study.current:
            self.study.current['complete'] = False
            self.study.finish()
        await self.store.async_save(self.saved())
        if self.home_status:
            await self.home_status.async_close()



async def setup(hass, endpoint, grant, register_command):
    config = endpoint['co2_proposal']
    settings = config['shadow_study']
    declared_states = [settings[key] for key in ('closed_state', 'tilted_state', 'open_state') if key in settings]
    if len(set(declared_states)) != len(declared_states) or any(value in UNAVAILABLE for value in declared_states):
        raise ValueError('Window states must be distinct and usable')
    identity = study_identity(endpoint, hass.config.time_zone)
    store = Store(hass, 1, DOMAIN + '_co2_shadow', private=True, atomic_writes=True)
    saved = await store.async_load() or {}
    study = ShadowStudy(
        threshold=config['threshold_ppm'], hold_seconds=config['hold_seconds'],
        max_age_seconds=config['max_age_seconds'], tz=ZoneInfo(hass.config.time_zone),
        episodes=saved.get('episodes', []) if saved.get('identity') == identity else (),
    )
    runtime = Runtime(hass, endpoint, store, study, identity)
    hass.data[DOMAIN]['co2_shadow'] = runtime

    def check_sources(connection):
        if runtime.closed or not connection.user.is_active:
            raise ValueError('CO₂ shadow pilot unavailable')
        for entity in (config['sensor'], settings['window'], settings['calendar']):
            if not connection.user.permissions.check_entity(entity, POLICY_READ):
                raise ValueError('CO₂ shadow pilot read access denied')

    def authorized(connection):
        proof, paired_endpoint = grant(hass, connection)
        if paired_endpoint is not runtime.endpoint:
            raise ValueError('CO₂ shadow pilot unavailable')
        check_sources(connection)
        device = proof['deviceId']
        return DeviceBinding(device, connection.user.id, paired_endpoint['id'],
                             approval=hass.data[DOMAIN]['grants'].records[device])

    if settings.get('home_status'):
        from .home_status_ha import setup as setup_home_status
        runtime.home_status = await setup_home_status(runtime, authorized, check_sources, register_command)

    def response(connection, msg, result):
        try:
            authorized(connection)
            runtime.tick()
            connection.send_result(msg['id'], result(dt_util.utcnow()))
        except ValueError:
            connection.send_error(msg['id'], 'frame_denied', 'CO₂ shadow decision unavailable or invalid')

    @websocket_api.websocket_command({
        vol.Required('type'): DOMAIN + '/co2_shadow_job', vol.Required('version'): 1,
    })
    @callback
    def get(_hass, connection, msg):
        response(connection, msg, lambda now: {'job': study.job(now)})

    @websocket_api.websocket_command({
        vol.Required('type'): DOMAIN + '/co2_shadow_result', vol.Required('version'): 1,
        vol.Required('jobId'): vol.Match(r'^[0-9a-f]{32}$'),
        vol.Required('decision'): vol.In(DECISIONS),
        vol.Required('reasons'): vol.All([vol.In(REASONS)], vol.Length(max=3)),
    })
    @callback
    def submit(_hass, connection, msg):
        def record(now):
            study.submit(now, msg['jobId'], msg['decision'], msg['reasons'])
            return {'recorded': True}
        response(connection, msg, record)

    @websocket_api.websocket_command({
        vol.Required('type'): DOMAIN + '/co2_snapshot', vol.Required('version'): 1,
        vol.Required('endpoint'): str,
    })
    @callback
    def quiet_card(_hass, connection, msg):
        if msg['endpoint'] == endpoint['id']:
            connection.send_result(msg['id'], {'version': 1, 'proposal': None})
        else:
            connection.send_error(msg['id'], 'frame_denied', 'CO₂ proposal unavailable')

    async def report(_call):
        return score(study.episodes)

    register_command(hass, get)
    register_command(hass, submit)
    register_command(hass, quiet_card)
    async_register_admin_service(hass, DOMAIN, REPORT, report, supports_response=SupportsResponse.ONLY)
    runtime.cancels.extend((
        async_track_state_change_event(hass, [config['sensor'], settings['window']], runtime.tick),
        async_track_state_report_event(hass, [config['sensor']], runtime.tick),
        async_track_time_interval(hass, runtime.tick, timedelta(seconds=5)),
        async_track_time_interval(hass, runtime.async_refresh_calendar, timedelta(minutes=1)),
    ))
    if lighting := settings.get('lighting_advisor'):
        runtime.cancels.append(async_track_state_report_event(hass, [lighting['illuminance']], runtime.capture_lighting))
    hass.async_create_task(runtime.async_refresh_calendar())
