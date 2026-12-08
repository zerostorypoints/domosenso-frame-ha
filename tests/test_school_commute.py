from datetime import datetime
from importlib import import_module
from zoneinfo import ZoneInfo

from test_home_status_agent_transport import transport_module


def setup():
    transport_module()
    return import_module('timer_package.school_commute')


def test_heavy_noon_rain_changes_morning_travel_and_picks_both_buses():
    module = setup()
    start = datetime.fromisoformat('2026-11-30T07:30:00+01:00')
    end = datetime.fromisoformat('2026-11-30T11:40:00+01:00')
    route = {'line':'X1', 'home_walk_minutes':5, 'school_walk_minutes':5,
             'home_stop':'Home stop', 'school_stop':'School stop',
             'dates':{'2026-11-30':{'outbound':[[430,436],[440,446]],'return':[[704,710],[710,716]]}}}
    forecast = {'outbound':{'condition':'rainy','temperatureC':5,'rain':'light'},
                'return':{'condition':'pouring','temperatureC':9,'rain':'heavy'}}
    policy = module.commute_policy(None, route, None, forecast, start, end, ZoneInfo('Europe/Zurich'))
    leave, option = policy['bus'], module.bus_pair(route, start, end, ZoneInfo('Europe/Zurich'))
    assert option['outboundAt'].hour == 7 and option['outboundAt'].minute == 10
    assert option['returnAt'].hour == 11 and option['returnAt'].minute == 50
    assert leave == option


def test_light_rain_keeps_the_route_and_heavy_rain_offers_the_declared_walk():
    module = setup()
    forecast = {'outbound': {'rain':'light','temperatureC':11}, 'return': {'rain':'dry','temperatureC':13}}
    assert tuple(module.commute_policy(None, {}, None, forecast, None, None, None)) == ('regular','extra_time')
    forecast['return']['rain'] = 'heavy'
    assert tuple(module.commute_policy(None, None, 19, forecast, None, None, None)) == ('walk_umbrella',)
    assert tuple(module.commute_policy(None, None, None, forecast, None, None, None)) == ('check_route',)


def test_heavy_rain_policy_defaults_to_every_declared_alternative_and_can_be_limited():
    module = setup()
    start = datetime.fromisoformat('2026-11-30T07:30:00+01:00')
    end = datetime.fromisoformat('2026-11-30T11:40:00+01:00')
    bus = {'line':'X1', 'home_walk_minutes':5, 'school_walk_minutes':5,
           'home_stop':'Home stop', 'school_stop':'School stop',
           'dates':{'2026-11-30':{'outbound':[[430,436]],'return':[[706,712]]}}}
    forecast = {'outbound': {'rain':'heavy','temperatureC':9}, 'return': {'rain':'dry','temperatureC':10}}
    zone = ZoneInfo('Europe/Zurich')
    policy = lambda heavy: tuple(module.commute_policy(heavy, bus, 19, forecast, start, end, zone))
    assert policy(None) == ('bus', 'walk_umbrella')
    assert policy('bus') == ('bus',)
    assert policy('walk_umbrella') == ('walk_umbrella',)
    assert policy('none') == ('check_route',)


def test_hourly_forecast_keeps_unknowns_and_converts_precipitation_units():
    module = setup()
    start = datetime.fromisoformat('2026-11-30T06:50:00+01:00')
    end = datetime.fromisoformat('2026-11-30T07:10:00+01:00')
    rows = module.read_hours([
        {'datetime':'2026-11-30T06:00:00+01:00','condition':'rainy','temperature':42,'precipitation':.04},
        {'datetime':'2026-11-30T07:00:00+01:00','condition':'rainy','temperature':40,'precipitation':.2},
    ], '°F', 'in')
    assert module.trip_weather(rows, start, end)['rain'] == 'heavy'
    assert module.trip_weather(rows, start, end)['temperatureC'] < 5
    assert module.trip_weather(rows, start.replace(hour=10), end.replace(hour=11)) is None


def test_a_route_limits_heavy_rain_only_to_an_alternative_it_declares():
    module = setup()
    assert module.valid_heavy_rain({'mode':'bike', 'heavy_rain':'none'})
    assert module.valid_heavy_rain({'mode':'scooter', 'rain_walk_minutes':19, 'heavy_rain':'walk_umbrella'})
    for route in ({'mode':'bike', 'heavy_rain':'bus'}, {'mode':'walk', 'heavy_rain':'walk_umbrella'}):
        try:
            module.valid_heavy_rain(route)
        except ValueError:
            continue
        raise AssertionError(route)
