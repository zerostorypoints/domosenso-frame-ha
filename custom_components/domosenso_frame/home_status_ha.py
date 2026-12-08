"""Expose current Home status, validated analysis and feedback over HA WebSocket."""

from asyncio import timeout
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.core import callback
from homeassistant.helpers.storage import Store

from .co2_shadow import DECISIONS
from .co2_proposal import DOMAIN
from .home_status import FEEDBACK, REASONS, HomeStatus
from .home_status_agent_ha import setup as setup_agent
from .home_status_agent_transport import DeviceBinding, JOB_ID, LIGHTING_RESULT_FIELDS, PLANT_RESULT_FIELDS
from .home_status_insights import (TrendWindow, WeatherProjection, display_label, read_pm25,
                                  read_weather, same_weather)
from .home_status_lighting import LightingAdvisor
from .school_departures import SchoolDepartures, confirmed_away
from .school_commute import read_hours


PROFILE_DOMAIN = 'domosenso_home_profile'
PATTERN = 'recurring_ventilation'
JOB_SESSION = DOMAIN + '_home_status_job'
LIGHTING_SESSION = DOMAIN + '_home_status_lighting_job'


@dataclass(frozen=True)
class Projection:
    provider: object
    revision: int
    sources: frozenset
    data: dict

    def permits(self, previous):
        return (
            self.provider is previous.provider
            and self.revision == previous.revision
            and previous.sources <= self.sources
        )

    def same_job_context(self, previous):
        if previous is None or not self.permits(previous):
            return False
        # The countdown can advance while the model is running.
        return (self.data | {'minutesToPhase': None}) == (previous.data | {'minutesToPhase': None})


@dataclass(frozen=True)
class ContextJob:
    base_id: str
    wire_id: str
    projection: Projection | None

    def matches(self, base_id, projection):
        return base_id == self.base_id and (
            self.projection is None if projection is None else projection.same_job_context(self.projection)
        )


@dataclass(frozen=True)
class OutcomeOrigin:
    connection: object
    projection: Projection | None
    binding: DeviceBinding | None = None
    weather: WeatherProjection | None = None


class StatusRuntime:
    def __init__(self, store, runtime, policy, authorized, check_sources):
        self.store = store
        self.runtime = runtime
        self.policy = policy
        self.authorized = authorized
        self.check_sources = check_sources
        self.agent = None
        self.plant_trial = None
        self.plant_audit = None
        self.jobs = {}
        self.contextual_offer = None
        self.trend = TrendWindow()
        lighting = runtime.config.get('shadow_study', {}).get('lighting_advisor')
        self.lighting = LightingAdvisor(lighting, self.state) if lighting else None
        school = runtime.config.get('shadow_study', {}).get('school_departures')
        self.school = SchoolDepartures(school, ZoneInfo(runtime.hass.config.time_zone) if school else None) if school else None
        self.school_weather_entity = runtime.endpoint.get('display', {}).get('weather')
        self.school_forecast = bool(school and runtime.config.get('shadow_study', {}).get('school_forecast')
                                    and self.school_weather_entity and self.school_weather_entity.startswith('weather.'))
        self.school_forecast_retry = None

    @callback
    def capabilities(self):
        fields = {'homeStatusVersion': 1}
        if self.plant_trial is not None:
            fields['homeStatusPlantTrialVersion'] = 1
        if self.runtime.hass.data.get(PROFILE_DOMAIN) is not None:
            fields['homeStatusContextVersion'] = 1
        if self.agent.enabled():
            fields['homeStatusAgentVersion'] = fields['homeStatusInsightsVersion'] = 1
            if self.plant_audit is not None:
                fields['homeStatusPlantAuditVersion'] = fields['homeStatusPlantAuditMapVersion'] = 1
                if self.plant_audit.window:
                    fields['homeStatusPlantWindowAuditVersion'] = 1
            if self.lighting is not None:
                fields['homeStatusLightingVersion'] = 1
            if self.agent.sessions is not None:
                fields['homeStatusAgentTransportVersion'] = 1
                if self.school is not None:
                    fields['homeStatusSchoolVersion'] = 2 if self.school_forecast else 1
        return fields

    @callback
    def project(self, now, connection):
        provider = self.runtime.hass.data.get(PROFILE_DOMAIN)
        if provider is None:
            return None
        sources = set()

        def can_read(entity):
            if connection.user.permissions.check_entity(entity, POLICY_READ):
                sources.add(entity)
                return True
            return False

        context = provider.project(now, can_read, self.runtime.identity)
        if context is not None:
            return Projection(provider, provider.revision, frozenset(sources), deepcopy(context))
        return None

    def can_read(self, connection, entity):
        return connection.user.permissions.check_entity(entity, POLICY_READ)

    def state(self, entity):
        states = getattr(self.runtime.hass, 'states', None)
        return states.get(entity) if states is not None else None

    def sensor_age(self):
        settings = self.runtime.hass.data.get(DOMAIN, {}).get('settings', {})
        return timedelta(seconds=settings.get('stale_seconds', 900))

    def weather(self, now, connection):
        return read_weather(self.runtime.endpoint, now, self.state, lambda eid: self.can_read(connection, eid),
                            sensor_age=self.sensor_age())

    def school_weather(self, now, connection):
        projection = self.weather(now, connection)
        return ({key: projection.data[key] for key in ('condition', 'temperatureC')}
                if projection else None)

    def can_read_school_forecast(self, connection):
        return self.school_forecast and self.can_read(connection, self.school_weather_entity)

    async def refresh_school_forecast(self, now):
        from homeassistant.exceptions import HomeAssistantError

        if self.school_forecast_retry and now < self.school_forecast_retry:
            return
        self.school_forecast_retry = now + timedelta(minutes=5)
        entity = self.school_weather_entity
        state = self.state(entity)
        if not state or state.state in ('unavailable','unknown'):
            return
        try:
            async with timeout(8):
                result = await self.runtime.hass.services.async_call(
                    'weather','get_forecasts',{'entity_id':entity,'type':'hourly'},
                    blocking=True,return_response=True)
            rows = result[entity]['forecast']
            if isinstance(rows,list):
                self.school.hours = read_hours(rows,state.attributes.get('temperature_unit'),
                                               state.attributes.get('precipitation_unit'))
                self.school.forecast_until = now + timedelta(minutes=20)
        except (HomeAssistantError,TimeoutError,KeyError,TypeError):
            pass

    def school_snapshot(self, now, connection, version):
        if self.school is None or not self.agent.enabled():
            raise ValueError('School departures unavailable')
        self.check_sources(connection)
        binding = self.authorized(connection)
        if version == 2 and not self.school_forecast:
            raise ValueError('School forecast unavailable')
        def departed(row):
            entity = self.school.routes[row.key].get('departure_confirmation')
            return bool(entity and self.can_read(connection, entity)
                        and confirmed_away(self.state(entity), now))
        return {'reminders': self.school.snapshot(now, binding, lambda: self.school_weather(now, connection),
                                                   version, self.can_read_school_forecast(connection),
                                                   confirmed_away=departed)}

    @callback
    def snapshot(self, now, version, connection):
        if version >= 3 and not self.agent.enabled():
            raise ValueError('Home Status insights unavailable')
        snapshot = self.policy.snapshot(now)
        projection = self.project(now, connection) if version >= 2 else None
        weather = self.weather(now, connection) if version >= 3 else None
        if self.contextual_offer and self.policy.offer:
            offer_id, origin = self.contextual_offer
            if self.policy.offer['id'] == offer_id:
                compatible = self.can_reuse(projection, origin, connection)
                if compatible and origin.weather:
                    compatible = same_weather(origin.weather, weather if version >= 3 else self.weather(now, connection))
                if not compatible:
                    if snapshot['state'] == 'suggestion':
                        snapshot['state'] = 'monitoring'
                    snapshot.update(recommendation=None, feedbackId=None)
        if version >= 2:
            snapshot.update(version=version, context=projection.data if projection else None)
        if version >= 3:
            window_entity = self.runtime.config.get('shadow_study', {}).get('window')
            window_state = self.state(window_entity) if window_entity and self.can_read(connection, window_entity) else None
            due = self.agent.schedule.next_interval if self.policy.sample and self.policy.window else None
            snapshot.update(
                insight=self.agent.insight(now, connection, projection, weather),
                nextCheckAt=max(now, due).isoformat() if due is not None else None,
                weather=weather.data if weather else None,
                trend=self.trend.snapshot(now) if self.policy.sample else [],
                windowLabel=display_label(window_state.attributes.get('friendly_name')) if window_state else None,
                pm25=read_pm25(self.runtime.endpoint, now, self.state, lambda eid: self.can_read(connection, eid),
                               self.sensor_age()),
            )
        if version >= 4:
            snapshot['lighting'] = self.lighting_snapshot(now, connection)
        return snapshot

    def lighting_snapshot(self, now, connection):
        if self.lighting is None:
            return None
        binding = self.authorized(connection)
        current = self.lighting.inputs(now, lambda entity: self.can_read(connection, entity))
        return self.lighting.snapshot(now, binding, current)

    @callback
    def observe_lighting(self, now):
        if self.lighting is not None and self.agent.enabled():
            self.lighting.observe(now)

    def forget_lighting(self, connection):
        if self.lighting is not None:
            self.lighting.forget(connection)
        connection.subscriptions.pop(LIGHTING_SESSION, None)

    async def lighting_response(self, connection, msg, *, job):
        binding = await self.agent.authorize(connection)
        if self.lighting is None or not self.agent.enabled():
            raise ValueError('Lighting advice unavailable')
        now = self.runtime.tick()
        current = self.lighting.inputs(now, lambda entity: self.can_read(connection, entity))
        if job:
            pending = self.lighting.job(now, connection, binding, current)
            if pending is not None:
                connection.subscriptions.setdefault(LIGHTING_SESSION, lambda: self.lighting.forget(connection))
            else:
                self.forget_lighting(connection)
            return {'job': pending}
        self.lighting.submit(now, connection, binding, current, msg['jobId'], msg['decision'], msg['reason'])
        self.forget_lighting(connection)
        return {'recorded': True}

    @callback
    def job(self, now, version, connection):
        if self.agent.enabled():
            self.forget_job(connection)
            return None
        job = self.policy.job(now)
        if version == 1:
            return job
        if job is None:
            self.forget_job(connection)
            return None
        projection = self.project(now, connection)
        issued = self.jobs.get(connection)
        if issued is None or not issued.matches(job['id'], projection):
            issued = ContextJob(job['id'], uuid4().hex, projection)
            self.jobs[connection] = issued
            connection.subscriptions.setdefault(JOB_SESSION, lambda: self.jobs.pop(connection, None))
        return job | {'id': issued.wire_id, 'context': projection.data if projection else None}

    @callback
    def forget_job(self, connection):
        self.jobs.pop(connection, None)
        connection.subscriptions.pop(JOB_SESSION, None)

    async def submit(self, now, connection, msg):
        if self.agent.enabled():
            raise ValueError('Ventilation agent owns Home Status')
        if msg['version'] == 1:
            self.policy.submit(now, msg['jobId'], msg['decision'], msg['reasons'], msg['remember'])
            return
        job = self.policy.job(now)
        issued = self.jobs.get(connection)
        if not job or not issued or msg['jobId'] != issued.wire_id:
            raise ValueError('Status context job expired')
        projection = self.project(now, connection)
        if not issued.matches(job['id'], projection):
            self.forget_job(connection)
            raise ValueError('Status context changed')
        phase = projection.data['phase'] if projection else None
        pattern = msg.get('observation') == PATTERN
        if pattern and (phase is None or not projection.data['candidate']):
            raise ValueError('Status profile has no matching ventilation evidence')

        self.policy.submit(now, job['id'], msg['decision'], msg['reasons'], msg['remember'],
                           recommendation_id=issued.wire_id)
        self.forget_job(connection)
        if projection and self.policy.offer:
            self.contextual_offer = (issued.wire_id, OutcomeOrigin(connection, projection))
        if pattern:
            await projection.provider.async_suggest_pattern(
                self.runtime.identity, phase, projection.revision, now,
            )

    @callback
    def feedback(self, now, connection, msg):
        if msg['version'] >= 3 and not self.agent.enabled():
            raise ValueError('Home Status insights unavailable')
        origin = None
        if self.contextual_offer:
            offer_id, candidate = self.contextual_offer
            if offer_id == msg['recommendationId'] and self.policy.offer:
                projection = self.project(now, connection) if msg['version'] >= 2 else None
                if (not self.can_reuse(projection, candidate, connection)
                        or (candidate.weather and msg['action'] == 'defer'
                            and not same_weather(candidate.weather, self.weather(now, connection)))):
                    raise ValueError('Status profile feedback no longer authorized')
                if candidate.projection is not None:
                    origin = OutcomeOrigin(connection, candidate.projection, candidate.binding, candidate.weather)
        outcome = self.policy.feedback(now, msg['recommendationId'], msg['action'], outcome_origin=origin)
        if outcome:
            self.publish_outcome(now, outcome)

    @callback
    def can_reuse(self, projection, origin, connection):
        if origin.binding is None:
            if connection is not origin.connection:
                return False
        else:
            try:
                if not self.agent.enabled() or self.authorized(connection) != origin.binding:
                    return False
            except ValueError:
                return False
        if origin.weather and not all(self.can_read(connection, entity) for entity in origin.weather.sources):
            return False
        return origin.projection is None or (projection is not None and projection.permits(origin.projection))

    @callback
    def apply_agent_assessment(self, now, connection, projection, row, binding=None, weather=None):
        origin = OutcomeOrigin(connection, projection, binding, weather)
        offer = self.policy.accept_agent_assessment(now, row)
        if offer:
            self.contextual_offer = (offer['id'], origin) if (projection or binding or weather) else None
        elif self.policy.offer is None:
            self.contextual_offer = None
        return origin

    @callback
    def observe(self, now, sample, trend, window, return_at, calendar_fresh):
        outcome = self.policy.observe(now, sample, trend, window, return_at, calendar_fresh,
                                      agent_mode=self.agent.enabled())
        if self.agent.enabled():
            self.trend.observe(now, sample)
        self.agent.observe(now, self.policy.assessment_facts(), window)
        self.observe_lighting(now)
        if self.policy.offer is None:
            self.contextual_offer = None
        self.schedule_save()
        if outcome:
            self.publish_outcome(now, outcome)

    @callback
    def publish_outcome(self, now, outcome):
        origin, measurement = outcome
        self.runtime.hass.async_create_task(self.async_record_outcome(now, origin, measurement))

    async def async_record_outcome(self, now, origin, measurement):
        try:
            self.authorized(origin.connection)
            projection = self.project(now, origin.connection)
            if projection and self.can_reuse(projection, origin, origin.connection):
                await projection.provider.async_record_outcome(
                    self.runtime.identity, measurement, origin.projection.data['phase'], now,
                )
        except ValueError:
            # A revoked grant or a measurement outside the provider's evidence bounds.
            return

    @callback
    def saved(self):
        return self.policy.saved() | {'identity': self.runtime.identity}

    @callback
    def schedule_save(self):
        if self.policy.dirty:
            self.policy.dirty = False
            self.store.async_delay_save(self.saved, 1)

    async def plant_audit_response(self, connection, msg, action, *, binding=None):
        audit = self.plant_audit
        if audit is None or not self.agent.enabled():
            raise ValueError('Plant audit unavailable')
        binding = binding or self.authorized(connection)
        now = self.runtime.tick()
        def can_read(entity):
            return self.can_read(connection, entity)
        if action == 'plant_job':
            return await audit.next_job(now, binding, can_read, msg['version'])
        if action == 'plant_result':
            return await audit.submit(now, binding, can_read, msg['jobId'], msg['pick'], msg['version'])
        if msg['version'] == 3:
            result = await audit.map_snapshot(can_read)
            if self.authorized(connection) != binding:
                raise ValueError('Plant audit access changed')
            return result
        return audit.snapshot(now, can_read, msg['version'])

    async def async_close(self):
        if self.plant_audit is not None:
            self.plant_audit.close()
        if self.plant_trial is not None:
            self.plant_trial.close()
        await self.agent.async_close()
        if self.lighting is not None:
            for connection in tuple(self.lighting.pending):
                self.forget_lighting(connection)
        for connection in tuple(self.jobs):
            self.forget_job(connection)
        await self.store.async_save(self.saved())


async def setup(runtime, authorized, check_sources, register_command):
    hass = runtime.hass
    store = Store(hass, 1, DOMAIN + '_home_status', private=True, atomic_writes=True)
    saved = await store.async_load() or {}
    status = HomeStatus(
        label=runtime.config['label'], threshold=runtime.study.threshold, max_age=runtime.study.max_age,
        saved=saved if saved.get('identity') == runtime.identity else None,
    )
    home_status = StatusRuntime(store, runtime, status, authorized, check_sources)
    home_status.agent = await setup_agent(home_status, register_command)
    plant_config = runtime.config.get('shadow_study', {}).get('plant_trial')
    if plant_config:
        from .home_status_plants import setup as setup_plant_trial
        home_status.plant_trial = await setup_plant_trial(hass, plant_config)
    audit_config = runtime.config.get('shadow_study', {}).get('plant_audit')
    if audit_config:
        from .home_status_plant_audit import setup as setup_plant_audit
        home_status.plant_audit = await setup_plant_audit(hass, audit_config)

    def deny(connection, msg):
        connection.send_error(msg['id'], 'frame_denied', 'Home status unavailable or expired')

    def respond(connection, msg, resolve, *, browser=False):
        try:
            if browser:
                if msg['endpoint'] != runtime.endpoint['id']:
                    raise ValueError('Unknown endpoint')
                check_sources(connection)
            else:
                authorized(connection)
            result = resolve(runtime.tick())
            home_status.schedule_save()
            connection.send_result(msg['id'], result)
        except ValueError:
            deny(connection, msg)

    def command(name, *, browser=False, observation=False, versions=(1, 2), **fields):
        schema = {
            vol.Required('type'): DOMAIN + '/' + name,
            vol.Required('version'): 1 if browser else vol.All(int, vol.In(versions)),
            **{vol.Required(key): value for key, value in fields.items()},
        }
        if observation:
            schema[vol.Optional('observation')] = vol.Any(None, PATTERN)
        return websocket_api.websocket_command(schema)

    @command('home_status', versions=(1, 2, 3, 4))
    @callback
    def snapshot(_hass, connection, msg):
        respond(connection, msg, lambda now: home_status.snapshot(now, msg['version'], connection))

    @command('home_status_school', versions=(1,2))
    @callback
    def school(_hass, connection, msg):
        respond(connection, msg, lambda now: home_status.school_snapshot(now, connection, msg['version']))

    @command('home_status_snapshot', browser=True, endpoint=str)
    @callback
    def browser_snapshot(_hass, connection, msg):
        respond(connection, msg, lambda now: home_status.snapshot(now, 1, connection), browser=True)

    @command('home_status_job')
    @callback
    def job(_hass, connection, msg):
        respond(connection, msg, lambda now: {'job': home_status.job(now, msg['version'], connection)})


    @command('home_status_result', jobId=JOB_ID, decision=vol.In(DECISIONS), observation=True,
             reasons=vol.All([vol.In(REASONS)], vol.Length(max=3)), remember=bool)
    @websocket_api.async_response
    async def result(_hass, connection, msg):
        if msg['version'] == 1 and 'observation' in msg:
            connection.send_error(msg['id'], 'invalid_format', 'observation requires Home Status version 2')
            return
        try:
            authorized(connection)
            await home_status.submit(runtime.tick(), connection, msg)
            home_status.schedule_save()
            connection.send_result(msg['id'], {'recorded': True})
        except ValueError:
            deny(connection, msg)

    @command('home_status_feedback', versions=(1, 2, 3, 4), recommendationId=JOB_ID, action=vol.In(FEEDBACK))
    @callback
    def feedback(_hass, connection, msg):
        def record(now):
            home_status.feedback(now, connection, msg)
            return home_status.snapshot(now, msg['version'], connection)
        respond(connection, msg, record)

    async def lighting_response(connection, msg, *, job):
        try:
            connection.send_result(msg['id'], await home_status.lighting_response(connection, msg, job=job))
        except ValueError:
            deny(connection, msg)

    @command('home_status_lighting_job', versions=(1,))
    @websocket_api.async_response
    async def lighting_job(_hass, connection, msg):
        await lighting_response(connection, msg, job=True)

    @command('home_status_lighting_result', versions=(1,), **LIGHTING_RESULT_FIELDS)
    @websocket_api.async_response
    async def lighting_result(_hass, connection, msg):
        await lighting_response(connection, msg, job=False)

    @command('home_status_plant_trial', versions=(1,), action=vol.In(('read', 'start')))
    @websocket_api.async_response
    async def plant_trial(_hass, connection, msg):
        try:
            binding = authorized(connection)
            trial = home_status.plant_trial
            if trial is None or not all(home_status.can_read(connection, entity) for entity in trial.entities):
                raise ValueError('Plant trial unavailable')
            payload = await trial.request(runtime.tick(), msg['action'])
            if authorized(connection) != binding or not all(home_status.can_read(connection, entity) for entity in trial.entities):
                raise ValueError('Plant trial access changed')
            connection.send_result(msg['id'], payload)
        except ValueError:
            deny(connection, msg)

    async def audit_response(connection, msg, action):
        try:
            result = await home_status.plant_audit_response(connection, msg, action)
            connection.send_result(msg['id'], result)
        except ValueError:
            deny(connection, msg)

    @command('home_status_plant_audit', versions=(1, 2, 3))
    @websocket_api.async_response
    async def audit_snapshot(_hass, connection, msg):
        await audit_response(connection, msg, 'snapshot')

    @command('home_status_plant_job', versions=(1, 2))
    @websocket_api.async_response
    async def audit_job(_hass, connection, msg):
        await audit_response(connection, msg, 'plant_job')

    @command('home_status_plant_result', versions=(1, 2), **PLANT_RESULT_FIELDS)
    @websocket_api.async_response
    async def audit_result(_hass, connection, msg):
        await audit_response(connection, msg, 'plant_result')

    for handler in (snapshot, school, browser_snapshot, job, result, feedback, lighting_job, lighting_result,
                    plant_trial, audit_snapshot, audit_job, audit_result):
        register_command(hass, handler)
    return home_status
