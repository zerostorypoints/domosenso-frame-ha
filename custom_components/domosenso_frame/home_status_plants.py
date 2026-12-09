"""Compare two plant light measurements over a fixed local Recorder window."""

from asyncio import Lock
from datetime import datetime, timedelta
from math import isfinite
from statistics import median
from zoneinfo import ZoneInfo

DURATION = timedelta(hours=48)
STEP = timedelta(minutes=15)
MAX_GAP = timedelta(minutes=45)
MEASURES = ('current_lux', 'candidate_lux', 'candidate_temperature')
EMPTY = {'currentLux': None, 'candidateLux': None, 'minC': None}
UNITS = ('lx', 'lx', '°C')


def reading(value, unit):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    low, high = (0, 200_000) if unit == 'lx' else (-40, 90)
    return number if isfinite(number) and low <= number <= high else None


def samples(rows, times):
    """Hold the previous value briefly, ending the hold at an invalid observation."""
    rows = iter(rows)
    following = next(rows, None)
    latest = None
    for time in times:
        while following is not None and following[0] <= time:
            latest = following
            following = next(rows, None)
        yield latest[1] if latest and time - latest[0] <= MAX_GAP else None


def assess(start, end, zone, series, limit):
    times = [start + i * STEP for i in range((end - start) // STEP)]
    daylight = [time for time in times if 8 <= time.astimezone(zone).hour < 16]
    pairs = [(a, b) for a, b in zip(samples(series[0], daylight), samples(series[1], daylight))
             if a is not None and b is not None]
    thermal = [value for value in samples(series[2], times) if value is not None]
    if len(pairs) * 4 < len(daylight) * 3 or len(thermal) * 4 < len(times) * 3:
        return {'state': 'insufficient', **EMPTY}
    a, b = map(median, zip(*pairs))
    minimum = min(value for time, value in series[2] if start <= time < end and value is not None)
    result = 'too_cold' if minimum <= limit else 'better' if b - a >= max(30, a * 0.2) else 'similar'
    return {'state': result, 'currentLux': round(a), 'candidateLux': round(b), 'minC': round(minimum, 1)}


class PlantTrial:
    def __init__(self, config, zone, store, state, history, schedule, saved):
        self.config = config
        self.zone = zone
        self.store = store
        self.state = state
        self.history = history
        self.schedule = schedule
        self.lock = Lock()
        self.entities = [config[key] for key in MEASURES]
        self.identity = self.entities + [config['min_temperature_c'], str(zone)]
        self.record = dict(saved.get('record') or {}) if saved.get('identity') == self.identity else {}
        self.cancel = None

    def fresh(self, now):
        for entity, unit in zip(self.entities, UNITS):
            state = self.state(entity)
            if (not state or state.attributes.get('unit_of_measurement') != unit
                    or reading(state.state, unit) is None
                    or not timedelta(0) <= now - state.last_updated <= MAX_GAP):
                return False
        return True

    async def save(self, record):
        await self.store.async_save({'identity': self.identity, 'record': record})
        self.record = record

    def arm(self):
        if self.record and not self.record.get('result'):
            due = datetime.fromisoformat(self.record['startedAt']) + DURATION
            self.cancel = self.schedule(self.complete, due)

    async def complete(self, now):
        async with self.lock:
            if not self.record or self.record.get('result'):
                return
            start = datetime.fromisoformat(self.record['startedAt'])
            due = start + DURATION
            if now < due:
                return
            series = await self.history(start, due, self.entities)
            result = assess(start, due, self.zone, series, self.config['min_temperature_c'])
            await self.save(self.record | {'result': result})

    async def request(self, now, action):
        if action == 'start':
            async with self.lock:
                if not self.record:
                    if not self.fresh(now):
                        raise ValueError('The configured sensors need fresh measurements')
                    await self.save({'startedAt': now.isoformat()})
                    self.arm()
        await self.complete(now)
        started = self.record.get('startedAt')
        result = self.record.get('result') or {
            'state': 'measuring' if started else 'ready' if self.fresh(now) else 'waiting', **EMPTY,
        }
        return {
            'name': self.config['label'], 'current': self.config['current_label'],
            'candidate': self.config['candidate_label'], 'startedAt': started,
            'endsAt': (datetime.fromisoformat(started) + DURATION).isoformat() if started else None,
            **result,
        }

    def close(self):
        if self.cancel:
            self.cancel()


async def setup(hass, config):
    from homeassistant.components.recorder import get_instance, history
    from homeassistant.helpers.event import async_track_point_in_utc_time
    from homeassistant.helpers.storage import Store
    from homeassistant.util import dt as dt_util

    store = Store(hass, 1, 'domosenso_frame_plant_trial', private=True, atomic_writes=True)

    async def read_history(start, end, entities):
        rows = await get_instance(hass).async_add_executor_job(
            history.get_significant_states, hass, start, end, entities, None, False, False,
        )
        return [
            [(row.last_updated, reading(row.state, unit) if row.attributes.get('unit_of_measurement') == unit else None)
             for row in rows.get(entity, []) if start <= row.last_updated < end]
            for entity, unit in zip(entities, UNITS)
        ]

    def schedule(callback, due):
        return async_track_point_in_utc_time(hass, callback, max(due, dt_util.utcnow()))

    trial = PlantTrial(config, ZoneInfo(hass.config.time_zone), store, hass.states.get,
                       read_history, schedule, await store.async_load() or {})
    trial.arm()
    return trial
