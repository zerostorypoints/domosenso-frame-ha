from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from test_home_status_agent_transport import transport_module
from importlib import import_module


def rig():
    transport_module()
    school = import_module('timer_package.school_departures')
    route = {'label': 'Alex', 'mode': 'bike', 'minutes': 15}
    now = datetime.fromisoformat('2026-11-30T07:10:00+01:00')
    events = [
        {'summary': 'School A', 'start': '2026-11-30T07:40:00+01:00', 'end': '2026-11-30T11:30:00+01:00'},
        {'summary': 'School A', 'start': '2026-12-01', 'end': '2026-12-02'},
        {'summary': 'Private appointment', 'start': '2026-11-30T07:42:00+01:00', 'end': '2026-11-30T08:30:00+01:00'},
    ]
    runtime = school.SchoolDepartures({'School A': route})
    runtime.observe(events, now + timedelta(hours=2))
    wet = {'condition': 'rainy', 'temperatureC': 7}
    weather = [wet]
    binding = SimpleNamespace(device='device')
    return runtime, now, binding, lambda: weather[0], weather


def test_scoped_tool_reads_and_verified_reminder():
    runtime, now, binding, read_weather, weather = rig()
    scope = object()
    job = runtime.dispatch('school_job', {}, scope, binding, now, read_weather)['job']['id']
    with pytest.raises(ValueError):
        runtime.dispatch('school_read', {'jobId': job, 'tool': 'school_calendar'}, object(), binding, now, read_weather)
    msg = {'jobId': job, 'choice': 'extra_time'}
    with pytest.raises(ValueError):
        runtime.dispatch('school_result', msg, scope, binding, now, read_weather)
    for tool in ('school_weather', 'school_commute', 'school_calendar'):
        value = runtime.dispatch('school_read', {'jobId': job, 'tool': tool}, scope, binding, now, read_weather)['data']
        assert 'School A' not in str(value)
    assert runtime.dispatch('school_result', msg, scope, binding, now, read_weather) == {'recorded': True}
    assert runtime.snapshot(now, binding, read_weather) == []
    rows = runtime.snapshot(now + timedelta(minutes=7), binding, read_weather)
    assert [(row['label'], row['leaveAt'], row['choice']) for row in rows] == [
        ('Alex', '2026-11-30T06:20:00+00:00', 'extra_time'),
    ]
    assert runtime.snapshot(now + timedelta(minutes=16), binding, read_weather) == []
    assert runtime.snapshot(now + timedelta(minutes=7), SimpleNamespace(device='other'), read_weather) == []
    weather[0] = {'condition': 'sunny', 'temperatureC': 12}
    assert runtime.snapshot(now + timedelta(minutes=7), binding, read_weather) == []


def test_calendar_changed_or_stale_suppresses_reminder():
    runtime, now, binding, read_weather, _ = rig()
    job = runtime.dispatch('school_job', {}, object(), binding, now, read_weather)
    assert job['job']
    assert runtime.dispatch('school_job', {}, object(), binding, now + timedelta(hours=3), read_weather)['job'] is None
    runtime.observe([], now + timedelta(minutes=3))
    assert runtime.dispatch('school_job', {}, object(), binding, now, read_weather)['job'] is None


def test_reminder_uses_calendar_when_the_model_has_not_answered():
    runtime, now, binding, read_weather, _ = rig()
    first_visible = now + timedelta(minutes=10)
    assert not runtime.snapshot(first_visible - timedelta(seconds=1), binding, read_weather, 2)
    assert runtime.snapshot(first_visible, binding, read_weather, 2) == [{
        'label': 'Alex', 'mode': 'bike', 'choice': 'regular',
        'leaveAt': '2026-11-30T06:25:00+00:00', 'until': '2026-11-30T06:30:00+00:00',
        'weather': {'outbound': None, 'return': None}, 'clothing': None,
    }]
    assert runtime.dispatch('school_job', {'version': 2}, object(), binding, first_visible, read_weather)['job']
    assert not runtime.snapshot(first_visible, binding, read_weather, 2, confirmed_away=lambda row: True)
    assert not runtime.snapshot(first_visible + timedelta(minutes=10), binding, read_weather, 2)


def test_forecast_refresh_keeps_compatible_advice_and_updates_the_display():
    runtime, now, binding, read_weather, _ = rig()
    commute = import_module('timer_package.school_commute')
    scope = object()
    when = now + timedelta(minutes=11)
    request = {'version': 2}

    def set_forecast(temperature, condition='sunny'):
        runtime.hours = commute.read_hours([
            {'datetime': at, 'condition': condition, 'temperature': temperature}
            for at in ('2026-11-30T07:00:00+01:00', '2026-11-30T11:00:00+01:00')
        ], '°C', 'mm')
        runtime.forecast_until = when + timedelta(minutes=10)

    set_forecast(12)
    job = runtime.dispatch('school_job', request, scope, binding, now, read_weather)['job']
    for tool in ('school_calendar', 'school_commute', 'school_weather'):
        runtime.dispatch('school_read', request | {'jobId': job['id'], 'tool': tool},
                         scope, binding, now, read_weather)

    set_forecast(13)
    runtime.dispatch('school_result', request | {'jobId': job['id'], 'choice': 'regular', 'clothing': 'layer'},
                     scope, binding, when, read_weather)
    set_forecast(14)
    current, = runtime.snapshot(when, binding, read_weather, 2)
    assert current['clothing'] == 'layer'
    assert current['weather']['outbound']['temperatureC'] == 14
    assert runtime.dispatch('school_job', request, scope, binding, when, read_weather)['job'] is None

    set_forecast(2)
    current, = runtime.snapshot(when, binding, read_weather, 2)
    assert current['clothing'] is None
    assert runtime.dispatch('school_job', request, scope, binding, when, read_weather)['job']


def test_fallback_respects_the_forecast_on_the_return_trip():
    runtime, now, binding, read_weather, _ = rig()
    commute = import_module('timer_package.school_commute')
    runtime.routes['school a'].update(mode='scooter', rain_walk_minutes=19)
    runtime.observe([{
        'summary': 'School A', 'start': '2026-11-30T07:40:00+01:00', 'end': '2026-11-30T11:30:00+01:00',
    }], now + timedelta(minutes=2))
    runtime.hours = commute.read_hours([
        {'datetime': '2026-11-30T07:00:00+01:00', 'condition': 'sunny', 'temperature': 12},
        {'datetime': '2026-11-30T11:00:00+01:00', 'condition': 'pouring', 'temperature': 12},
    ], '°C', 'mm')
    runtime.forecast_until = now + timedelta(minutes=30)
    reminder, = runtime.snapshot(now, binding, read_weather, 2)
    assert reminder['choice'] == 'walk_umbrella'
    assert reminder['leaveAt'] == '2026-11-30T06:21:00+00:00'
    assert reminder['clothing'] is None
    assert not runtime.snapshot(now + timedelta(minutes=3), binding, read_weather, 2)


def test_transport_rejects_entity_ids_and_service_calls():
    import voluptuous as vol

    transport = transport_module()
    body = {'version': 1, 'action': 'school_read', 'jobId': 'a' * 32, 'tool': 'school_weather'}
    assert transport.validate_payload(body) == body
    for invalid in (
        body | {'tool': 'light.turn_off'},
        body | {'entity_id': 'weather.another_home'},
        body | {'action': 'call_service'},
        body | {'version': True},
    ):
        with pytest.raises((ValueError, vol.Invalid)):
            transport.validate_payload(invalid)


def test_confirmed_presence_filter_is_per_route_and_time_limit_remains_default():
    runtime, now, binding, read_weather, _ = rig()
    scope = object()
    job_id = runtime.dispatch('school_job', {}, scope, binding, now, read_weather)['job']['id']
    for tool in ('school_calendar', 'school_commute', 'school_weather'):
        runtime.dispatch('school_read', {'jobId':job_id,'tool':tool}, scope, binding, now, read_weather)
    runtime.dispatch('school_result', {'jobId':job_id,'choice':'extra_time'}, scope, binding, now, read_weather)
    when = now + timedelta(minutes=7)
    assert runtime.snapshot(when, binding, read_weather, confirmed_away=lambda row: False)
    assert not runtime.snapshot(when, binding, read_weather, confirmed_away=lambda row: row.label == 'Alex')
    assert runtime.snapshot(when, binding, read_weather, confirmed_away=lambda row: row.label == 'Sam')
    assert not runtime.snapshot(now + timedelta(minutes=20), binding, read_weather)


def test_confirmed_presence_requires_a_live_local_and_upstream_sample():
    transport_module()
    module = import_module('timer_package.school_departures')
    now = datetime.fromisoformat('2026-11-30T07:05:00+01:00')
    state = SimpleNamespace(state='on',last_reported=now,
                            attributes={'observed_at':now.isoformat()})
    assert module.confirmed_away(state,now)
    state.state='unavailable'
    assert not module.confirmed_away(state,now)
    state.state='on'
    state.attributes['restored']=True
    assert not module.confirmed_away(state,now)
    state.attributes.pop('restored')
    state.attributes['observed_at']=(now-timedelta(minutes=2)).isoformat()
    assert not module.confirmed_away(state,now)
    state.attributes['observed_at']=now.isoformat()
    state.last_reported=now-timedelta(seconds=40)
    assert not module.confirmed_away(state,now)
