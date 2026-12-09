"""Prepare measured plant comparisons and store decisions from the paired local model."""

import asyncio
from datetime import datetime, timedelta
from statistics import median
from uuid import uuid4
from zoneinfo import ZoneInfo

from .home_status_plants import reading, samples
from .home_status_plant_map import project
from .home_status_plant_window import WINDOW_HISTORY, nearby, summaries

DAYS = 7
STEP = timedelta(minutes=15)
WORK_TTL = timedelta(seconds=75)
INTERVAL = timedelta(hours=24)
MAX_PLANTS = 64
SOURCE_KEYS = ('brightness', 'temperature', 'moisture')
UNITS = ('lx', '°C', '%')


def safe_label(value, limit=72):
    if not isinstance(value, str):
        return ''
    return ''.join(ch for ch in value.strip() if ch.isprintable())[:limit]


def soil_value(value):
    try:
        value = float(value)
    except (ValueError, TypeError):
        return None
    return value if 0 <= value <= 100 else None


def recommendation_options(plant, points):
    """Only emit candidates supported by matched light and measured temperatures."""
    if not plant['species']:
        return [{'code': 'identify', 'site': None}]
    if plant['lux'] is None or plant['minC'] is None:
        return [{'code': 'unavailable', 'site': None}]
    warm, bright = [], []
    limit = plant['coldLimit']
    for entity, location, paired in points:
        if (location['nights'] < 4 or location['minC'] is None
                or location['minC'] <= limit or len(paired) < 4):
            continue
        own, target = map(median, zip(*paired))
        row = {'name': location['name'], 'room': location['room'], 'lux': round(target),
               'currentLux': round(own), 'minC': location['minC'], 'days': len(paired)}
        if plant['coldNights'] and location['minC'] - plant['minC'] >= 2 and target >= own * .75:
            warm.append((entity, row))
        if (plant['lightLow'] and not plant['coldNights'] and target - own >= max(30, own * .3)
                and sum(b > a for a, b in paired) * 4 >= len(paired) * 3):
            bright.append((entity, row))
    warm.sort(key=lambda entry: (entry[1]['minC'], entry[1]['lux']), reverse=True)
    bright.sort(key=lambda entry: (entry[1]['lux'] - entry[1]['currentLux'], entry[1]['minC']), reverse=True)
    options = ([{'code': 'soil', 'site': None}] if plant['soilLow'] else [])
    for key, choices in (('warm', warm), ('light', bright)):
        options.extend({'code': f'{key}_{index}', 'site': site, '_site': entity}
                       for index, (entity, site) in enumerate(choices[:2], 1))
    if plant['coldNights']:
        options.append({'code': 'cold', 'site': None})
    if plant['lightLow'] and not plant['coldNights'] and ('soil' not in {item['code'] for item in options} or bright):
        options.append({'code': 'inspect', 'site': None})
    return options + [{'code': 'keep', 'site': None}]


def time_windows(now, zone):
    end = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=DAYS)
    times = [[start + timedelta(days=d, minutes=15 * j) for j in range(96)] for d in range(DAYS)]
    return start, end, [[t for t in day if 8 <= t.hour < 16] for day in times], [
        [t for t in day if t.hour < 7] for day in times]


def readings_by_day(series, windows):
    return [list(samples(series, times)) for times in windows]


def usable(values):
    known = [v for v in values if v is not None]
    return known if len(known) * 4 >= len(values) * 3 else []


def pair_days(first, second):
    comparable = []
    for a, b in zip(first, second):
        pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
        if len(pairs) * 4 >= len(a) * 3:
            comparable.append(tuple(map(median, zip(*pairs))))
    return comparable


def build_jobs(inventory, series, daylight, nights, exposure=None):
    measured = {}
    for id, plant in inventory.items():
        lux_id, temp_id, _ = plant['sensors']
        lights = readings_by_day(series.get(lux_id, []), daylight)
        temperatures = [usable(d) for d in readings_by_day(series.get(temp_id, []), nights)]
        observed = [reading for day in temperatures for reading in day]
        daylight_medians = [median(day) for row in lights if (day := usable(row))]
        count = sum(bool(day) for day in temperatures)
        limit = plant['coldLimit']
        measured[id] = {
            **{k: plant[k] for k in ('name', 'room', 'species', 'care', 'coldLimit', 'soil', 'soilLow', 'lightLow')},
            'lux': round(median(daylight_medians)) if len(daylight_medians) >= 4 else None,
            'minC': round(min(observed), 1) if count >= 4 else None,
            'coldNights': sum(sum(v < limit for v in day) >= 2 for day in temperatures) if count >= 4 else 0,
            'nights': count,
            'lights': lights,
        }
    result = []
    for id, own in measured.items():
        points = [(other_id, other, pair_days(own['lights'], other['lights']))
                  for other_id, other in measured.items() if other_id != id]
        plant = {key: value for key, value in own.items() if key not in ('nights', 'lights')}
        window = (exposure or {}).get(id)
        options = recommendation_options(plant, points)
        if window:
            plant['window'] = window
            if plant['species'] and window['actionable']:
                options.insert(0, {'code': 'draft', 'site': None})
        result.append({'plant': plant, 'options': options, '_plant': id})
    return result


def show_row(job, picked):
    p = job['plant']
    return {'name': p['name'], 'room': p['room'], 'species': p['species'], 'action': picked['code'].split('_')[0],
            'lux': p['lux'], 'minC': p['minC'], 'soil': p['soil'], 'coldNights': p['coldNights'],
            'site': picked['site'], '_plant': job.get('_plant'), '_site': picked.get('_site'), **({'window': p['window']} if 'window' in p else {})}


class PlantAudit:
    def __init__(self, hass, config, store, saved, read_history, read_floorplan=None, area_name=None):
        self.hass = hass
        self.config = config
        self.store = store
        self.saved = saved if saved.get('config') == config else {}
        self.read_history = read_history
        self.read_floorplan = read_floorplan
        self.area_name = area_name or (lambda _: '')
        self.window = config.get('window_exposure')
        self.zone = ZoneInfo(hass.config.time_zone)
        self.lock = asyncio.Lock()
        self.preparing = None
        self.retry_at = None
        self.jobs = []
        self.sources = []
        self.rows = []
        self.pending = None
        self.attempt = 0

    def inventory(self, now):
        plants = {}
        for row in sorted(self.hass.states.async_all('plant'), key=lambda s: s.entity_id):
            attrs = row.attributes
            if attrs.get('domosenso_plant') is not True:
                continue
            sensors = attrs.get('sensors') or {}
            linked = [sensors.get(metric) for metric in SOURCE_KEYS]
            if any(not isinstance(entity, str) or not entity.startswith('sensor.') for entity in linked):
                continue
            name = safe_label(attrs.get('friendly_name'))
            if not name:
                continue
            profile = self.config['profiles'].get(row.entity_id, {})
            soil_state = self.hass.states.get(linked[2])
            soil = soil_value(soil_state.state) if (
                soil_state and soil_state.attributes.get('unit_of_measurement') == '%'
                and now - soil_state.last_updated <= timedelta(hours=2)
            ) else None
            bands = attrs.get('domosenso_bands') or {}
            minimum = soil_value(bands.get('min_moisture'))
            alert = attrs.get('problem') or ''
            plants[row.entity_id] = {
                'name': name, 'room': safe_label(attrs.get('domosenso_room')),
                'species': profile.get('species', ''), 'care': profile.get('care', ''),
                'coldLimit': profile.get('cold_limit_c', 15), 'sensors': linked,
                'soil': soil, 'soilLow': soil is not None and minimum is not None and soil < minimum and 'moisture low' in alert,
                'lightLow': 'brightness low' in alert,
            }
            if len(plants) == MAX_PLANTS:
                break
        return plants

    @staticmethod
    def inventory_sources(plants):
        return sorted({entity for id, p in plants.items() for entity in (id, *p['sensors'])})

    @staticmethod
    def check(can_read, sources):
        if not all(can_read(entity) for entity in sources):
            raise ValueError('Plant audit source access changed')

    async def prepare(self, inventory, sources, now):
        try:
            exposure = {}
            if self.window and self.window['window'] in sources and self.read_floorplan:
                dashboard = await self.read_floorplan(self.window['dashboard'])
                locations = {entity: distance for entity, distance in
                             nearby(dashboard, self.window['window'], self.window['radius_m']).items()
                             if entity in inventory}
                if locations:
                    measures = {inventory[entity]['sensors'][1]: '°C' for entity in locations}
                    measures.update({self.window['window']: 'contact', self.window['outside_temperature']: '°C'})
                    window_series = await self.read_history(now - WINDOW_HISTORY, now, measures)
                    exposure = await self.hass.async_add_executor_job(
                        summaries, inventory, locations, window_series, self.window, now, self.zone)
            start, end, light_times, night_times = time_windows(now, self.zone)
            measures = {entity: unit for plant in inventory.values() for entity, unit in zip(plant['sensors'][:2], UNITS)}
            series = await self.read_history(start, end, measures)
            self.jobs = await self.hass.async_add_executor_job(build_jobs, inventory, series, light_times, night_times, exposure)
            self.sources = sources
            self.rows = []
            self.attempt = 0
        finally:
            self.preparing = None

    def due(self):
        at = self.saved.get('at')
        if at:
            return datetime.fromisoformat(at) + INTERVAL
        return None

    def _snapshot(self, can_read):
        self.check(can_read, self.saved.get('sources', []))
        if self.jobs:
            self.check(can_read, self.sources)
        total = len(self.jobs) + len(self.rows) if self.jobs else len(self.saved.get('rows', []))
        rows = self.saved.get('rows', [])
        if not rows and self.jobs:
            rows = self.rows
        due = self.due()
        return {'at': self.saved.get('at'), 'nextAt': due.isoformat() if due else None,
                'rows': rows, 'done': len(self.rows) if self.jobs else total, 'total': total}

    def snapshot(self, now, can_read, version=1):
        result = self._snapshot(can_read)
        result['rows'] = [
            {k: ('keep' if version < 2 and k == 'action' and v == 'draft' else v)
             for k, v in row.items() if not k.startswith('_') and (version >= 2 or k != 'window')}
            for row in result['rows']
        ]
        return result

    async def map_snapshot(self, can_read):
        result = self._snapshot(can_read)
        if not result['rows'] or not self.read_floorplan:
            return project(result, None, {}, self.area_name)
        dashboard = await self.read_floorplan(self.window['dashboard'] if self.window else 'floorplan')
        result = self._snapshot(can_read)
        sources = self.saved.get('sources', []) if self.saved.get('rows') else self.sources
        plants = {}
        for entity in sources:
            state = self.hass.states.get(entity) if entity.startswith('plant.') else None
            if not state or state.attributes.get('domosenso_plant') is not True:
                continue
            plants[entity] = {
                'name': safe_label(state.attributes.get('friendly_name')),
                'room': safe_label(state.attributes.get('domosenso_room')),
                'photo': state.attributes.get('entity_picture'),
            }
        contact = self.window['window'] if self.window and self.window['window'] in sources else None
        return project(result, dashboard, plants, self.area_name, contact)

    async def next_job(self, now, binding, can_read, version=1):
        async with self.lock:
            if not self.jobs:
                due = self.due()
                if (not due or now >= due) and not self.preparing and (not self.retry_at or now >= self.retry_at):
                    inventory = self.inventory(now)
                    sources = self.inventory_sources(inventory)
                    self.check(can_read, sources)
                    if self.window:
                        optional = [self.window['window'], self.window['outside_temperature']]
                        if all(can_read(entity) for entity in optional):
                            sources = sorted(set(sources + optional))
                    self.retry_at = now + timedelta(minutes=3)
                    if inventory:
                        self.preparing = self.hass.async_create_background_task(self.prepare(inventory, sources, now),
                                                                                 'DomoSenso plant audit preparation')
                return {'job': None}
            self.check(can_read, self.sources)
            if self.pending and now < self.pending[2]:
                return {'job': self.pending[0] if binding == self.pending[1] and version == self.pending[3] else None}
            if self.attempt >= 3:
                await self.record(now, {'code': 'unavailable', 'site': None})
                return {'job': None}
            self.attempt += 1
            prepared = self.jobs[0]
            job = {'id': uuid4().hex, 'plant': prepared['plant'],
                   'options': [{k: v for k, v in option.items() if k != '_site'} for option in prepared['options']]}
            if version < 2:
                job['plant'] = {k: v for k, v in job['plant'].items() if k != 'window'}
                job['options'] = [option for option in job['options'] if option['code'] != 'draft']
            self.pending = (job, binding, now + WORK_TTL, version)
            return {'job': job}

    async def record(self, now, picked):
        row = show_row(self.jobs[0], picked)
        if len(self.jobs) == 1:
            saved = {'at': now.isoformat(), 'rows': [*self.rows, row], 'sources': self.sources, 'config': self.config}
            await self.store.async_save(saved)
            self.saved = saved
        self.rows.append(row)
        self.jobs.pop(0)
        self.pending = None
        self.attempt = 0

    async def submit(self, now, binding, can_read, id, pick, version=1):
        async with self.lock:
            self.check(can_read, self.sources)
            if self.pending is None or self.pending[1] != binding or now >= self.pending[2] or self.pending[0]['id'] != id:
                raise ValueError('Plant audit job expired')
            if self.pending[3] != version:
                raise ValueError('Plant audit job version changed')
            option = next((row for row in self.pending[0]['options'] if row['code'] == pick), None)
            if option is None:
                raise ValueError('Unknown plant audit choice')
            picked = next(row for row in self.jobs[0]['options'] if row['code'] == option['code'])
            await self.record(now, picked)
            return {'recorded': True}

    def close(self):
        if self.preparing:
            self.preparing.cancel()


async def setup(hass, settings):
    from homeassistant.components.lovelace.const import LOVELACE_DATA
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.components.recorder import get_instance, history
    from homeassistant.helpers import area_registry
    from homeassistant.helpers.storage import Store

    store = Store(hass, 1, 'domosenso_frame_plant_audit', private=True, atomic_writes=True)

    async def read_history(start, end, measures):
        result = await get_instance(hass).async_add_executor_job(
            history.get_significant_states, hass, start, end, list(measures), None, True, False,
        )
        def value(row, unit):
            if unit == 'contact':
                return row.state if row.state in ('on', 'off') else None
            return reading(row.state, unit) if row.attributes.get('unit_of_measurement') == unit else None

        return {id: [(row.last_updated, value(row, measures[id])) for row in rows]
                for id, rows in result.items() if id in measures}

    async def read_floorplan(path):
        lovelace = hass.data.get(LOVELACE_DATA)
        dashboard = lovelace.dashboards.get(path) if lovelace else None
        try:
            return await dashboard.async_load(False) if dashboard else None
        except HomeAssistantError:
            return None

    def area_name(area_id):
        area = area_registry.async_get(hass).async_get_area(area_id) if isinstance(area_id, str) else None
        return safe_label(area.name) if area else ''

    return PlantAudit(hass, settings, store, await store.async_load() or {}, read_history, read_floorplan, area_name)
