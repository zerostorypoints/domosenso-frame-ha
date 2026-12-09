"""Bounded, authorized observations for the richer Home Status readout."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite

from .semantics import UNITS

WEATHER_AGE = timedelta(hours=2)
DEFAULT_SENSOR_AGE = timedelta(minutes=15)
TREND_AGE = timedelta(minutes=30)
TREND_POINTS = 12
BUCKET_SECONDS = TREND_AGE.total_seconds() / TREND_POINTS
WEATHER_REASONS = ('cold_outside', 'wet_weather')
WET_CONDITIONS = frozenset({'rainy', 'pouring', 'snowy', 'snowy-rainy', 'hail'})
WEATHER_CONDITIONS = WET_CONDITIONS | {
    'clear-night', 'cloudy', 'fog', 'lightning', 'lightning-rainy', 'partlycloudy',
    'sunny', 'windy', 'windy-variant', 'exceptional',
}


def weather_reasons(data):
    if data is None:
        return set()
    reasons = set()
    if (temperature := data['temperatureC']) is not None and temperature <= 5:
        reasons.add('cold_outside')
    if data['condition'] in WET_CONDITIONS:
        reasons.add('wet_weather')
    return reasons


def threshold_decision(facts, window):
    return 'show' if window == 'closed' and facts['ppm'] >= facts['thresholdPpm'] else 'skip'


@dataclass(frozen=True)
class WeatherProjection:
    data: dict
    sources: frozenset


def same_weather(previous, current):
    if previous is None or current is None:
        return previous is current
    old, new = previous.data, current.data
    if previous.sources != current.sources or old['condition'] != new['condition']:
        return False
    if weather_reasons(old) != weather_reasons(new):
        return False
    for key, tolerance in (('temperatureC', 2), ('humidityPercent', 10)):
        left, right = old[key], new[key]
        if left is None or right is None:
            if left is not right:
                return False
        elif abs(left - right) >= tolerance:
            return False
    return True


def fresh_state(entity, now, get_state, can_read, age):
    if not entity or not can_read(entity) or (state := get_state(entity)) is None:
        return None
    at = getattr(state, 'last_reported', None)
    return state if (
        isinstance(state.state, str) and state.state not in ('unknown', 'unavailable')
        and not state.attributes.get('restored')
        and isinstance(at, datetime) and at.tzinfo is not None and timedelta(0) <= now - at <= age
    ) else None


def bounded_value(value, low, high, *, text=False):
    if type(value) not in ((int, float, str) if text else (int, float)):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    return round(value, 1) if isfinite(value) and low <= value <= high else None


def temperature_c(value, unit, *, text=False):
    if unit == '°F':
        fahrenheit = bounded_value(value, -148, 212, text=text)
        return round((fahrenheit - 32) * 5 / 9, 1) if fahrenheit is not None else None
    return bounded_value(value, -100, 100, text=text) if unit == '°C' else None


def read_weather(endpoint, now, get_state, can_read, *, sensor_age=DEFAULT_SENSOR_AGE):
    temperature, humidity, condition = None, None, None
    used = {}
    entity = endpoint.get('display', {}).get('weather')
    state = (fresh_state(entity, now, get_state, can_read, WEATHER_AGE)
             if isinstance(entity, str) and entity.startswith('weather.') else None)
    if state:
        attrs = state.attributes
        temperature = temperature_c(attrs.get('temperature'), attrs.get('temperature_unit'))
        humidity = bounded_value(attrs.get('humidity'), 0, 100)
        condition = state.state if state.state in WEATHER_CONDITIONS else None
        if any(value is not None for value in (temperature, humidity, condition)):
            used[entity] = state.last_reported

    # Only existing sources explicitly marked outdoors can fill an absent observation.
    for topic in ('temperature', 'air'):
        for row in endpoint.get(topic, ()):
            if row.get('indoor') is not False or (temperature is not None and humidity is not None):
                continue
            entity = row.get('entity')
            state = (fresh_state(entity, now, get_state, can_read, sensor_age)
                     if isinstance(entity, str) and entity.startswith('sensor.') else None)
            if not state:
                continue
            attrs = state.attributes
            metric = row.get('metric') or ('temperature' if topic == 'temperature' else attrs.get('device_class'))
            unit = attrs.get('unit_of_measurement')
            if metric == 'temperature' and temperature is None:
                temperature = temperature_c(state.state, unit, text=True)
                if temperature is not None:
                    used[entity] = state.last_reported
            elif metric == 'humidity' and humidity is None and unit == '%':
                humidity = bounded_value(state.state, 0, 100, text=True)
                if humidity is not None:
                    used[entity] = state.last_reported

    if not used:
        return None
    return WeatherProjection({
        'temperatureC': temperature, 'humidityPercent': humidity, 'condition': condition,
        'observedAt': min(used.values()).isoformat(),
    }, frozenset(used))


def display_label(value):
    if not isinstance(value, str):
        return None
    return ''.join(char for char in value if char.isprintable()).strip()[:80] or None


def read_pm25(endpoint, now, get_state, can_read, age=DEFAULT_SENSOR_AGE):
    rows = [row for row in endpoint.get('air', ()) if row.get('metric') == 'pm2_5']
    if len(rows) != 1:
        return None
    row, = rows
    state = fresh_state(row.get('entity'), now, get_state, can_read, age)
    label = display_label(row.get('label'))
    if not state or not label:
        return None
    unit = state.attributes.get('unit_of_measurement')
    if not isinstance(unit, str) or unit not in UNITS['pm2_5']:
        return None
    value = bounded_value(state.state, 0, 100_000, text=True)
    if value is None:
        return None
    return {'value': value, 'unit': 'µg/m³', 'label': label, 'observedAt': state.last_reported.isoformat()}


class TrendWindow:
    def __init__(self):
        self.points = deque(maxlen=TREND_POINTS)

    def observe(self, now, sample):
        if sample is None:
            return
        value, at = sample
        if not isfinite(value) or not 0 <= value <= 100_000:
            return
        if not now - TREND_AGE <= at <= now or (self.points and at <= self.points[-1][0]):
            return
        bucket = at.timestamp() // BUCKET_SECONDS
        if self.points and self.points[-1][2] == bucket:
            self.points.pop()
        self.points.append((at, round(value), bucket))

    def snapshot(self, now):
        return [{'at': at.isoformat(), 'ppm': ppm} for at, ppm, _ in self.points if now - TREND_AGE <= at <= now]
