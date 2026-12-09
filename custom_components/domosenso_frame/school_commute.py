"""Reduce scoped hourly conditions and dated transit times into verified commute choices."""

from datetime import datetime, time, timedelta
from math import isfinite

from .co2_shadow import timed_event
from .home_status_insights import WEATHER_CONDITIONS, temperature_c

HEAVY_MM_PER_HOUR = 4
HEAVY_CONDITIONS = {'pouring', 'lightning-rainy'}
DANGEROUS = {'hail', 'lightning', 'lightning-rainy', 'snowy', 'snowy-rainy', 'exceptional'}
LIGHT_CONDITIONS = {'rainy'}
RAIN_PRIORITY = (None, 'dry', 'light', 'heavy', 'hazard')
CLOTHES = ('layer', 'warm_layer', 'gloves', 'rain_shell', 'rain_shell_gloves', 'waterproof_shoes')


def read_hours(records, temp_unit, precipitation_unit):
    hours = {}
    for row in records[:100]:
        if not isinstance(row, dict) or (start := timed_event(row.get('datetime'))) is None:
            continue
        condition = row.get('condition')
        if condition not in WEATHER_CONDITIONS:
            condition = None
        temp = temperature_c(row.get('temperature'), temp_unit)
        rate = row.get('precipitation')
        if type(rate) not in (int,float) or not isfinite(rate) or not 0 <= rate <= 250:
            rate = None
        elif precipitation_unit == 'in':
            rate *= 25.4
        elif precipitation_unit != 'mm':
            rate = None
        if condition in DANGEROUS:
            rain = 'hazard'
        elif condition in HEAVY_CONDITIONS or (rate is not None and rate >= HEAVY_MM_PER_HOUR):
            rain = 'heavy'
        elif condition in LIGHT_CONDITIONS or (rate is not None and rate > 0):
            rain = 'hazard' if temp is not None and temp <= 0 else 'light'
        else:
            rain = 'dry' if rate == 0 or condition is not None else None
        hours[start] = {'condition':condition, 'temperatureC':temp, 'rain':rain}
    return tuple(sorted(hours.items()))


def trip_weather(hours, start, end):
    rows = [(at, row) for at,row in hours if at < end and start < at + timedelta(hours=1)]
    if not rows:
        return None
    # A partial forecast can identify a wet spell, but cannot rule one out.
    cursor = start
    missing = False
    for at, _ in rows:
        missing |= at > cursor
        cursor = max(cursor, at + timedelta(hours=1))
    rain = max((row['rain'] for _,row in rows), key=RAIN_PRIORITY.index)
    if rain == 'dry' and (missing or cursor < end or any(row['rain'] is None for _,row in rows)):
        rain = None
    chosen = max((row for _,row in rows), key=lambda row: RAIN_PRIORITY.index(row['rain']))
    temperatures = [row['temperatureC'] for _,row in rows if row['temperatureC'] is not None]
    return {'condition':chosen['condition'], 'temperatureC':min(temperatures) if temperatures else None, 'rain':rain}


def bus_pair(config, start, end, timezone):
    day = start.astimezone(timezone).date()
    times = config['dates'].get(day.isoformat(), {})
    if end.astimezone(timezone).date() != day:
        return None
    home_walk = timedelta(minutes=config['home_walk_minutes'])
    school_walk = timedelta(minutes=config['school_walk_minutes'])
    midnight = datetime.combine(day, time.min, timezone)
    def local_pairs(direction):
        return ((midnight + timedelta(minutes=a), midnight + timedelta(minutes=b))
                for a,b in times.get(direction, ()))
    outward = [(a,b) for a,b in local_pairs('outbound')
               if start - timedelta(minutes=75) <= a and b + school_walk <= start]
    returning = [(a,b) for a,b in local_pairs('return')
                 if end + school_walk <= a <= end + timedelta(minutes=45)]
    if not outward or not returning:
        return None
    out, _ = max(outward)
    back, home = min(returning)
    return {'leaveAt':out - home_walk, 'outboundAt':out, 'returnAt':back, 'homeAt':home + home_walk}


HEAVY_RAIN_CHOICES = ('bus', 'walk_umbrella')


def valid_heavy_rain(route):
    """A route may limit heavy rain only to an alternative it declares."""
    needs = {'bus': 'bus', 'walk_umbrella': 'rain_walk_minutes'}.get(route.get('heavy_rain'))
    if needs and needs not in route:
        raise ValueError(f"heavy_rain {route['heavy_rain']} requires {needs}")
    return route


def commute_policy(heavy_rain, bus, walk_minutes, forecast, start, end, timezone):
    """Offer the route's declared alternatives in heavy rain; `heavy_rain` limits them to one or none."""
    rain = {leg['rain'] for leg in forecast.values() if leg}
    if 'hazard' in rain:
        return {'check_route':None}
    if 'heavy' in rain:
        allowed = HEAVY_RAIN_CHOICES if heavy_rain is None else (heavy_rain,)
        choices = {}
        if 'bus' in allowed and bus and (trip := bus_pair(bus, start, end, timezone)):
            choices['bus'] = trip
        if 'walk_umbrella' in allowed and walk_minutes:
            choices['walk_umbrella'] = None
        return choices or {'check_route':None}
    if 'light' in rain:
        return {'regular':None, 'extra_time':None}
    return {'regular':None}


def clothing_options(mode, choice, forecast):
    valid = [leg for leg in forecast.values() if leg]
    temperatures = [leg['temperatureC'] for leg in valid if leg['temperatureC'] is not None]
    cold = bool(temperatures and min(temperatures) <= 8)
    wet = any(leg['rain'] in ('light','heavy','hazard') for leg in valid)
    if wet and cold and mode in ('bike','scooter') and choice not in ('bus','walk_umbrella'):
        return ('rain_shell_gloves', 'rain_shell')
    if wet:
        return ('rain_shell', 'waterproof_shoes')
    if cold:
        return ('warm_layer','gloves') if mode in ('bike','scooter') else ('warm_layer',)
    return ('layer',) if temperatures else ()
