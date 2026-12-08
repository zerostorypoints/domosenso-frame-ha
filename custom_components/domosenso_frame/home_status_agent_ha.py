"""Keep scheduled paired decisions and share their bounded history with Frame Studio."""

from asyncio import Lock
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import callback
from homeassistant.helpers.storage import Store

from .co2_proposal import DOMAIN
from .home_status import ANALYSIS_TTL, REASONS, supported_reasons
from .home_status_agent import INTERVAL, AgentSchedule
from .home_status_insights import same_weather
from . import home_status_agent_transport as transport

PROFILE_DOMAIN = 'domosenso_home_profile'
JOB_SESSION = DOMAIN + '_home_status_agent_job'


@dataclass(frozen=True)
class IssuedJob:
    base_id: str
    wire_id: str
    projection: object
    version: int
    weather: object

    def matches(self, job, projection, version, weather):
        return (job is not None and self.base_id == job.id and self.version == version
                and self.same_context(projection, weather))

    def same_context(self, projection, weather):
        same_profile = self.projection is None if projection is None else projection.same_job_context(self.projection)
        return same_profile and (self.version == 1 or same_weather(self.weather, weather))


@dataclass(frozen=True)
class LatestAssessment:
    assessment: object
    issued: IssuedJob
    origin: object
    row: dict
    at: object


class AgentRuntime:
    def __init__(self, status, store, saved, opted_in):
        self.status = status
        self.runtime = status.runtime
        self.store = store
        self.opted_in = opted_in
        minutes = self.runtime.config.get('shadow_study', {}).get('agent_interval_minutes')
        interval = timedelta(minutes=minutes) if minutes else INTERVAL
        self.schedule = AgentSchedule(saved.get('rows', []), interval)
        self.issued = {}
        self.lock = Lock()
        self.closed = False
        self.sessions = None
        self.latest = None

    def provider(self):
        return self.runtime.hass.data.get(PROFILE_DOMAIN)

    def enabled(self):
        return self.opted_in and not self.closed and self.provider() is not None

    def enable_transport(self):
        self.sessions = transport.AgentSessions(self.forget_native)
        transport.register_view(self.runtime.hass)

    def binding_current(self, binding):
        state = self.runtime.hass.data.get(DOMAIN, {})
        grants = state.get('grants')
        current = grants.records.get(binding.device) if grants else None
        return (current is not None and current.get('state') == 'approved'
                and current.get('user') == binding.user and current.get('endpoint') == binding.endpoint
                and (binding.approval is None or current is binding.approval)
                and state.get('endpoints', {}).get(binding.endpoint) is self.runtime.endpoint)

    def mint(self, connection):
        binding = self.status.authorized(connection)
        if not self.enabled() or self.sessions is None or not binding or not self.binding_current(binding):
            raise ValueError('Ventilation agent session unavailable')
        if not transport.can_mint():
            raise ValueError('Ventilation agent requires HTTPS or a loopback connection')
        return self.sessions.issue(binding, self.binding_current,
                                   refresh_token_id=getattr(connection, 'refresh_token_id', None),
                                   provider=self.provider())

    async def authorize_native(self, session):
        if not self.enabled() or self.sessions is None or not self.sessions.current(session):
            raise ValueError('Ventilation agent session unavailable')
        binding = session.binding
        auth = self.runtime.hass.auth
        user = await auth.async_get_user(binding.user)
        refresh = auth.async_get_refresh_token(session.refresh_token_id) if session.refresh_token_id else None
        if (not self.enabled() or not self.sessions.current(session) or not self.binding_current(binding)
                or session.provider is not self.provider()
                or user is None or not user.is_active
                or (session.refresh_token_id and (refresh is None or refresh.user.id != binding.user))):
            self.sessions.retire(session)
            raise ValueError('Ventilation agent grant unavailable')
        session.user = user
        self.status.check_sources(session)

    async def authenticate_native(self, token):
        if self.sessions is None:
            raise ValueError('Ventilation agent session unavailable')
        session = self.sessions.resolve(token)
        await self.authorize_native(session)
        return session

    async def native_dispatch(self, session, msg):
        if msg['action'] in transport.LIGHTING_SCHEMA:
            return await self.status.lighting_response(session, msg, job=msg['action'] == 'lighting_job')
        if msg['action'] in transport.PLANT_SCHEMA:
            return await self.status.plant_audit_response(
                session, msg, msg['action'], binding=session.binding,
            )
        if msg['action'] in transport.SCHOOL_SCHEMA:
            school = self.status.school
            if school is None or (msg['version'] == 2 and not self.status.school_forecast):
                raise ValueError('School departures unavailable')
            now = self.runtime.tick()
            return school.dispatch(msg['action'], msg, session, session.binding, now,
                                   lambda: self.status.school_weather(now, session),
                                   self.status.can_read_school_forecast(session))
        if msg['action'] == 'job':
            return {'job': self.get(self.runtime.tick(), session, msg['version'])}
        await self.submit(session, msg)
        return {'recorded': True}

    def observe(self, now, facts, window):
        provider = self.provider()
        enabled = self.enabled()
        if not enabled or not facts or window is None:
            self.schedule.observe(now, None, None)
            self.clear_issued()
            self.latest = None
            if not enabled and self.sessions is not None:
                self.sessions.close()
            return
        # The return calendar is already a required read for the selected endpoint.
        calendar = self.runtime.config['shadow_study'].get('calendar')
        routine = provider.project(now, lambda entity: entity == calendar, self.runtime.identity)
        phase = None
        if routine and (minutes := routine['minutesToPhase']) is not None and minutes <= 30:
            phase = routine['phase']
        minutes = facts['minutesToReturn']
        routine = (None if minutes is None else minutes <= 30, phase)
        if self.latest:
            previous_reasons = set(self.latest.row['withProfile']['reasons']).intersection(REASONS)
            supported = supported_reasons(facts | {'change20mPpm': facts['change20mPpm'] or 0})
            if self.schedule.change(self.latest.assessment, facts, window, routine) or not previous_reasons <= supported:
                self.latest = None
        next_job = self.schedule.observe(now, facts, window, phase)
        current = self.schedule.job(now)
        if current is None or next_job is not None:
            self.clear_issued()
        if next_job and next_job.trigger != 'interval' and window == 'closed':
            self.status.policy.clear_agent_offer()

    def get(self, now, connection, version=1):
        job = self.schedule.job(now)
        if job is None:
            self.forget(connection)
            return None
        projection = self.status.project(now, connection)
        weather = self.status.weather(now, connection) if version == 2 else None
        issued = self.issued.get(connection)
        if not issued or not issued.matches(job, projection, version, weather):
            issued = IssuedJob(job.id, uuid4().hex, projection, version, weather)
            self.issued[connection] = issued
            connection.subscriptions.setdefault(JOB_SESSION, lambda: self.issued.pop(connection, None))
        return dict(id=issued.wire_id, facts=job.facts, context=projection.data if projection else None,
                    trigger=job.trigger, window=job.window,
                    **({'weather': issued.weather.data if issued.weather else None} if version == 2 else {}))

    def insight(self, now, connection, projection, weather):
        latest = self.latest
        if (not latest or not latest.at <= now < latest.at + ANALYSIS_TTL
                or not latest.issued.same_context(projection, weather)
                or not self.status.can_reuse(projection, latest.origin, connection)):
            return None
        return latest.row['withProfile'] | {'at': latest.row['at']}

    def forget(self, connection):
        self.issued.pop(connection, None)
        connection.subscriptions.pop(JOB_SESSION, None)

    def forget_native(self, session):
        self.forget(session)
        self.status.forget_lighting(session)
        if self.status.school is not None:
            self.status.school.forget(session)

    def clear_issued(self):
        for connection in tuple(self.issued):
            self.forget(connection)

    async def authorize(self, connection):
        if isinstance(connection, transport.NativeSession):
            await self.authorize_native(connection)
            return connection.binding
        return self.status.authorized(connection)

    async def submit(self, connection, msg):
        async with self.lock:
            await self.authorize(connection)
            if not self.enabled():
                raise ValueError('Ventilation agent unavailable')
            now = self.runtime.tick()
            issued = self.issued.get(connection)
            job = self.schedule.job(now)
            projection = self.status.project(now, connection)
            version = msg['version']
            weather = self.status.weather(now, connection) if version == 2 else None
            if (not issued or issued.wire_id != msg['jobId']
                    or not issued.matches(job, projection, version, weather)):
                raise ValueError('Ventilation agent assessment expired or changed')
            row = self.schedule.build_record(now, job, msg['withProfile'], msg['withoutProfile'],
                                             msg['screenOn'], wire_id=issued.wire_id,
                                             weather=issued.weather.data if issued.weather else None)
            await self.store.async_save({
                'identity': self.runtime.identity, 'rows': self.schedule.history_with(row),
            })
            still_current = self.schedule.job(now) is job
            self.schedule.accept(job, row)
            if still_current:
                self.clear_issued()
                try:
                    binding = await self.authorize(connection)
                except ValueError:
                    return
                if self.enabled() and issued.matches(job, self.status.project(now, connection), version,
                                                     self.status.weather(now, connection) if version == 2 else None):
                    if version == 1 and not isinstance(connection, transport.NativeSession):
                        binding = None
                    origin = self.status.apply_agent_assessment(now, connection, projection, row, binding, issued.weather)
                    self.latest = LatestAssessment(job, issued, origin, row, now) if row['withProfile'] else None

    async def async_close(self):
        self.closed = True
        if self.sessions is not None:
            self.sessions.close()
        self.clear_issued()
        async with self.lock:
            pass


async def setup(status, register_command):
    runtime = status.runtime
    hass = runtime.hass
    opted_in = runtime.config.get('shadow_study', {}).get('home_status_agent', False)
    store = None
    saved = {}
    if opted_in:
        store = Store(hass, 1, DOMAIN + '_home_status_agent', private=True, atomic_writes=True)
        loaded = await store.async_load() or {}
        if loaded.get('identity') == runtime.identity:
            saved = loaded
    agent = AgentRuntime(status, store, saved, opted_in)
    if opted_in and getattr(hass, 'http', None) is not None:
        agent.enable_transport()

    def command(name, *, versions=(1,), **fields):
        return websocket_api.websocket_command({
            vol.Required('type'): DOMAIN + '/' + name, vol.Required('version'): vol.All(int, vol.In(versions)),
            **{vol.Required(key): value for key, value in fields.items()},
        })

    def deny(connection, msg):
        connection.send_error(msg['id'], 'frame_denied', 'Ventilation agent unavailable or assessment expired')

    @command('home_status_agent_job', versions=transport.AGENT_VERSIONS)
    @callback
    def job(_hass, connection, msg):
        try:
            status.authorized(connection)
            if not agent.enabled():
                raise ValueError('Ventilation agent unavailable')
            connection.send_result(msg['id'], {'job': agent.get(runtime.tick(), connection, msg['version'])})
        except ValueError:
            deny(connection, msg)

    @command('home_status_agent_session')
    @callback
    def session(_hass, connection, msg):
        try:
            connection.send_result(msg['id'], agent.mint(connection))
        except ValueError:
            deny(connection, msg)

    @command('home_status_agent_result', versions=transport.AGENT_VERSIONS, jobId=transport.JOB_ID,
             withProfile=transport.ARM_V2, withoutProfile=transport.ARM_V2, screenOn=bool)
    @websocket_api.async_response
    async def result(_hass, connection, msg):
        try:
            await agent.submit(connection, msg)
            connection.send_result(msg['id'], {'recorded': True})
        except ValueError:
            deny(connection, msg)

    @command('home_status_agent_report', endpoint=str)
    @callback
    def report(_hass, connection, msg):
        try:
            if not connection.user.is_active or not getattr(connection.user, 'is_admin', False):
                raise ValueError('Ventilation agent report is administrator-only')
            if msg['endpoint'] != runtime.endpoint['id']:
                if msg['endpoint'] not in hass.data[DOMAIN]['endpoints']:
                    raise ValueError('Unknown endpoint')
                connection.send_result(msg['id'], {'enabled': False, 'rows': []})
                return
            status.check_sources(connection)
            enabled = agent.enabled()
            connection.send_result(msg['id'], {'enabled': enabled, 'rows': agent.schedule.report() if enabled else []})
        except ValueError:
            deny(connection, msg)

    for handler in (job, result, report, session):
        register_command(hass, handler)
    return agent
