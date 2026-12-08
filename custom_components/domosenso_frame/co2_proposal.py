"""One advisory ventilation rule for an explicitly configured endpoint."""

import asyncio
import math
import re
import uuid
from datetime import datetime, timedelta

from .timers import eligible

DOMAIN = 'domosenso_frame'


def co2_sample(state, now, max_age):
    """Return a fresh CO₂ measurement and the provider's reported timestamp."""
    if state is None:
        return None
    attrs = state.attributes
    if attrs.get('device_class') != 'carbon_dioxide' or attrs.get('unit_of_measurement') != 'ppm' or attrs.get('restored'):
        return None
    reported = getattr(state, 'last_reported', None)
    if not isinstance(reported, datetime) or reported.tzinfo is None or not timedelta(0) <= now - reported <= max_age:
        return None
    try:
        value = float(state.state)
    except (ValueError, TypeError):
        return None
    return (value, reported) if math.isfinite(value) and value >= 0 else None


class Proposal:
    """Track one observed episode and the exact timer run it started."""

    def __init__(self, config, now):
        self.config = config
        self.now = now
        self.max_age = timedelta(seconds=config['max_age_seconds'])
        self.lock = asyncio.Lock()
        self.latest = None
        self.high_since = None
        self.first_high_report = self.last_high_report = None
        self.offer_id = None
        self.snoozed_until = None
        self.dismissed = False
        self.run = None

    def update(self, state, timer, completion):
        now = self.now()
        self.latest = co2_sample(state, now, self.max_age)
        if self.latest is None or self.latest[0] <= self.config['threshold_ppm']:
            self.reset_episode()
        else:
            _, reported = self.latest
            if (self.high_since is None or self.high_since > now
                    or self.last_high_report and not timedelta(0) <= reported - self.last_high_report <= self.max_age):
                self.reset_episode()
                self.high_since = now
                self.first_high_report = reported
            self.last_high_report = reported
            if (not self.offer_id and not self.dismissed and reported > self.first_high_report
                    and self.held_seconds() >= self.config['hold_seconds']
                    and (self.snoozed_until is None or now >= self.snoozed_until)):
                self.offer_id = uuid.uuid4().hex
                self.snoozed_until = None
        self.update_run(timer, now, completion)

    def reset_episode(self):
        self.high_since = self.first_high_report = self.last_high_report = None
        self.offer_id = self.snoozed_until = None
        self.dismissed = False

    def held_seconds(self):
        return int((self.now() - self.high_since).total_seconds())

    def offered(self):
        return bool(self.offer_id and not self.dismissed)

    def begin(self, proposal_id):
        self.run = {'id': proposal_id, 'state': 'starting', 'before': self.latest[0]}

    def finish(self, outcome, after=None):
        self.run.update(state='result', outcome=outcome, until=self.now() + timedelta(minutes=2))
        if after is not None:
            self.run['after'] = after

    def applied(self, result):
        timer = result.get('timer', {})
        if result.get('status') == 'applied' and timer.get('state') == 'active' and timer.get('runId'):
            self.run.update(state='timing', run_id=timer['runId'], remainingSeconds=timer.get('remainingSeconds'))
        else:
            self.finish('unknown')
        # One explicit start attempt per high episode, including uncertain replies.
        if self.offer_id == self.run['id']:
            self.dismissed = True

    def update_run(self, timer, now, completion):
        if self.run is None or self.run['state'] == 'starting':
            return
        if self.run['state'] == 'result':
            if now >= self.run['until']:
                self.run = None
            return
        if timer['runId'] != self.run['run_id']:
            self.finish('unknown')
        elif timer['outcome'] == 'cancelled':
            self.finish('cancelled')
        elif timer['outcome'] == 'inferred_completed':
            self.finish('unknown')
        elif timer['outcome'] == 'completed':
            # A nominal deadline can precede actual completion (e.g. a delayed
            # event or manual finish). Wait for a report after confirmed completion.
            finished_at = completion or self.run.setdefault('finished_seen', now)
            self.run['state'] = 'checking'
            if self.latest and self.latest[1] > finished_at:
                self.finish('observed', self.latest[0])
            elif now - finished_at > self.max_age:
                self.finish('unknown')
        elif timer['state'] == 'active':
            self.run['timerPaused'] = False
            self.run.pop('unconfirmed_since', None)
            self.run['remainingSeconds'] = timer['remainingSeconds']
        else:
            self.run['remainingSeconds'] = timer.get('remainingSeconds')
            if timer['state'] == 'paused':
                self.run['timerPaused'] = True
                self.run.pop('unconfirmed_since', None)
            elif now - self.run.setdefault('unconfirmed_since', now) > timedelta(seconds=10):
                # The idle state can arrive before the corresponding timer event.
                self.finish('unknown')

    def snapshot(self, writable, timer):
        base = {'label': self.config['label'], 'durationSeconds': self.config['duration_seconds']}
        if self.run is not None:
            if self.run['state'] == 'starting':
                return None
            fields = {'id', 'state', 'remainingSeconds', 'timerPaused', 'before', 'after', 'outcome'}
            return {**base, **{key: value for key, value in self.run.items() if key in fields}}
        if not self.offered():
            return None
        return {
            **base, 'id': self.offer_id, 'state': 'offered', 'co2': self.latest[0],
            'threshold': self.config['threshold_ppm'], 'heldSeconds': self.held_seconds(),
            'snoozeSeconds': self.config['snooze_seconds'],
            'canDecide': writable, 'canStart': writable and timer['state'] == 'idle',
        }


def validate_message(msg, decision=False):
    fields = {'version', 'endpoint'}
    if decision:
        fields |= {'proposalId', 'choice'}
    if (set(msg) - fields - {'type', 'id'} or not fields <= msg.keys()
            or type(msg['version']) is not int or msg['version'] != 1
            or not isinstance(msg['endpoint'], str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', msg['endpoint'])):
        raise ValueError('Invalid CO₂ request')
    if decision and (not isinstance(msg['proposalId'], str) or not re.fullmatch(r'[a-f0-9]{32}', msg['proposalId'])
                     or msg['choice'] not in ('start', 'snooze', 'dismiss')):
        raise ValueError('Invalid CO₂ decision')


def timer_row(state, endpoint, pilot):
    engine = state['timers']
    timer = pilot.config['timer']
    if not state['timer_source_verified'](timer) or any(not eligible(engine.state_get(timer), e) for e in state['endpoints'].values()):
        raise ValueError('CO₂ timer unavailable')
    return engine.resolve(endpoint, engine.subject(timer), lambda eid: eid == timer, state['saved']['devices'])


def refresh(hass, state, endpoint, pilot):
    row = timer_row(state, endpoint, pilot)
    engine = state['timers']
    timer = engine.fact(row, state['saved']['devices'])
    completion = engine.observed_completion(row['entity'], timer['runId'])
    pilot.update(hass.states.get(pilot.config['sensor']), timer, completion)
    return timer


def access(hass, connection, endpoint_id, read, control, *, writing=False):
    state = hass.data[DOMAIN]
    endpoint = state['endpoints'].get(endpoint_id)
    pilot = state.get('co2_proposals', {}).get(endpoint_id)
    user = connection.user
    if not user.is_active or not pilot or not endpoint or endpoint.get('co2_proposal') != pilot.config:
        raise ValueError('CO₂ proposal unavailable')
    if any(not user.permissions.check_entity(pilot.config[key], read) for key in ('sensor', 'timer')):
        raise ValueError('CO₂ read access denied')
    writable = bool(endpoint.get('timers', {}).get('writeEnabled')
                    and user.permissions.check_entity(pilot.config['timer'], control))
    if writing and not writable:
        raise ValueError('CO₂ decision access denied')
    return state, endpoint, pilot, writable


def snapshot(hass, connection, msg, read, control):
    validate_message(msg)
    state, endpoint, pilot, writable = access(hass, connection, msg['endpoint'], read, control)
    timer = refresh(hass, state, endpoint, pilot)
    return {'version': 1, 'proposal': pilot.snapshot(writable, timer)}


async def decide(hass, connection, msg, read, control):
    validate_message(msg, True)
    endpoint_id, proposal_id, choice = msg['endpoint'], msg['proposalId'], msg['choice']
    state, _, pilot, _ = access(hass, connection, endpoint_id, read, control, writing=True)
    request = {'version': 1, 'endpoint': endpoint_id}

    def authorize():
        current, endpoint, configured, _ = access(hass, connection, endpoint_id, read, control, writing=True)
        if current is not state or configured is not pilot:
            raise ValueError('CO₂ configuration changed')
        timer_row(state, endpoint, pilot)
        return endpoint

    async with pilot.lock:
        endpoint = authorize()
        timer = refresh(hass, state, endpoint, pilot)
        if pilot.run and pilot.run['id'] == proposal_id and choice == 'start':
            return snapshot(hass, connection, request, read, control)
        if pilot.run or not pilot.offered() or pilot.offer_id != proposal_id:
            raise ValueError('CO₂ proposal expired')
        if choice == 'snooze':
            pilot.offer_id = None
            pilot.snoozed_until = pilot.now() + timedelta(seconds=pilot.config['snooze_seconds'])
        elif choice == 'dismiss':
            pilot.dismissed = True
        else:
            if timer['state'] != 'idle':
                raise ValueError('CO₂ timer already in use')
            pilot.begin(proposal_id)
            context = connection.context(msg)
            timer_entity = pilot.config['timer']

            async def service(name, data, _):
                observation = refresh(hass, state, authorize(), pilot)
                if pilot.offer_id != proposal_id or observation['state'] != 'idle' or name != 'start':
                    raise ValueError('CO₂ proposal expired before timer start')
                await hass.services.async_call('timer', 'start', data, blocking=True, context=context)

            timer_request = {
                **request, 'revision': 1, 'capability': 'timers.start', 'subjectId': timer['subjectId'],
                'requestId': 'co2:' + proposal_id, 'expectedStateRevision': timer['stateRevision'],
                'expectedRunId': timer['runId'], 'arguments': {'durationSeconds': pilot.config['duration_seconds']},
            }
            try:
                result = await state['timers'].execute(timer_request, authorize, lambda eid: eid == timer_entity,
                    state['saved']['devices'], service, context.id)
            except asyncio.CancelledError:
                pilot.applied({})
                raise
            except Exception:
                pilot.applied({})
                authorize()
            else:
                pilot.applied(result)
    return snapshot(hass, connection, request, read, control)


def setup(hass, register_command):
    """Monitor only explicitly configured sensors while dashboards sleep."""
    import voluptuous as vol
    from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
    from homeassistant.components import websocket_api
    from homeassistant.core import callback
    from homeassistant.helpers.event import async_track_state_change_event, async_track_state_report_event, async_track_time_interval

    state = hass.data[DOMAIN]
    configured = [(key, endpoint['co2_proposal']) for key, endpoint in state['endpoints'].items()
                  if 'co2_proposal' in endpoint]
    if len(configured) != 1:
        raise ValueError('Configure exactly one endpoint for the CO₂ pilot')
    key, policy = configured[0]
    state['co2_proposals'] = pilots = {key: Proposal(policy, state['timers'].now)}

    @callback
    def tick(_event):
        for key, pilot in pilots.items():
            endpoint = state['endpoints'].get(key)
            if endpoint and endpoint.get('co2_proposal') == pilot.config:
                try:
                    refresh(hass, state, endpoint, pilot)
                except ValueError:
                    pilot.reset_episode()

    sensors = list({pilot.config['sensor'] for pilot in pilots.values()})
    cancels = [
        async_track_state_change_event(hass, sensors, tick),
        async_track_state_report_event(hass, sensors, tick),
        async_track_time_interval(hass, tick, timedelta(seconds=5)),
    ]

    def close():
        for cancel in cancels:
            cancel()
    state['co2_close'] = close

    @websocket_api.websocket_command({vol.Required('type'): DOMAIN + '/co2_snapshot',
        vol.Required('version'): int, vol.Required('endpoint'): str})
    @callback
    def get(hass, connection, msg):
        try:
            connection.send_result(msg['id'], snapshot(hass, connection, msg, POLICY_READ, POLICY_CONTROL))
        except (KeyError, ValueError):
            connection.send_error(msg['id'], 'frame_denied', 'CO₂ proposal unavailable or access denied')

    @websocket_api.websocket_command({vol.Required('type'): DOMAIN + '/co2_decide',
        vol.Required('version'): int, vol.Required('endpoint'): str, vol.Required('proposalId'): str,
        vol.Required('choice'): vol.In({'start', 'snooze', 'dismiss'})})
    @websocket_api.async_response
    async def choose(hass, connection, msg):
        try:
            connection.send_result(msg['id'], await decide(hass, connection, msg, POLICY_READ, POLICY_CONTROL))
        except (KeyError, ValueError):
            connection.send_error(msg['id'], 'frame_denied', 'CO₂ decision expired or unavailable')

    register_command(hass, get)
    register_command(hass, choose)
