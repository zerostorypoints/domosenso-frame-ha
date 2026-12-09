"""Home Status v3 shares only fresh, scoped observations from the active agent."""

import asyncio
from datetime import timedelta
import importlib
from types import SimpleNamespace

import pytest

from test_home_profile_bridge import Connection, Store, bind
from test_home_status import START
from test_home_status_agent import AgentRig, WAIT, save
from test_timer_api import api_rig


WEATHER = 'weather.fictional'
OUTSIDE = 'sensor.outside_temperature'
WINDOW = 'binary_sensor.fictional_window'
COLD = {'decision': 'wait', 'reasons': ['cold_outside', 'wet_weather']}


def insights_module():
    api_rig()
    return importlib.import_module('timer_package.home_status_insights')


def ha_state(value, attrs, *, now=START):
    return SimpleNamespace(state=value, attributes=attrs, last_reported=now)


def test_weather_converts_mapped_values_and_uses_only_explicit_authorized_fallbacks():
    read = insights_module().read_weather
    states = {
        WEATHER: ha_state('rainy', {'humidity': 86, 'temperature': 41, 'temperature_unit': '°F'}),
        OUTSIDE: ha_state('7', {'unit_of_measurement': '°C'}),
        'sensor.indoor': ha_state('24', {'unit_of_measurement': '°C'}),
    }
    endpoint = {'display': {'weather': WEATHER}, 'temperature': [
        {'entity': 'sensor.indoor'}, {'entity': OUTSIDE, 'indoor': False},
    ]}
    weather = read(endpoint, START, states.get, lambda _: True)
    assert weather.data == {'temperatureC': 5, 'humidityPercent': 86, 'condition': 'rainy',
                            'observedAt': START.isoformat()}
    assert weather.sources == frozenset({WEATHER})
    fallback = read(endpoint, START, states.get, lambda entity: entity == OUTSIDE)
    assert fallback.data['temperatureC'] == 7 and fallback.data['condition'] is None
    assert read(endpoint, START, states.get, lambda _: False) is None
    assert read(endpoint, START + timedelta(hours=3), states.get, lambda _: True) is None


def test_trend_is_recent_sorted_and_bounded_even_with_many_reports():
    window = insights_module().TrendWindow()
    for minute in range(45):
        t = START + timedelta(minutes=minute)
        window.observe(t, (591 + minute, t))
    t = START + timedelta(minutes=44)
    trend = window.snapshot(t)
    assert len(trend) <= 12 and trend[-1] == {'at': t.isoformat(), 'ppm': 635}
    times = [row['at'] for row in trend]
    assert times == sorted(set(times)) and times[0] >= (t - timedelta(minutes=30)).isoformat()
    assert window.snapshot(t + timedelta(hours=1)) == []


def test_agent_weather_is_projected_validated_and_reported_without_changing_legacy_envelopes(bind, monkeypatch):
    monkeypatch.setattr(Store, 'async_save', save, raising=False)

    async def case():
        rig = AgentRig(bind)
        rig.endpoint['display'] = {'weather': WEATHER}
        rig.config['shadow_study']['window'] = WINDOW
        states = {
            WEATHER: ha_state('rainy', {'humidity': 86, 'temperature': 5, 'temperature_unit': '°C'}),
            WINDOW: ha_state('off', {'friendly_name': 'Fictional outside window'}),
        }
        rig.hass.states = states
        rig.connection.user.permissions.check_entity = lambda *_: True
        await rig.start()
        assert rig.home_status.capabilities()['homeStatusInsightsVersion'] == 1
        legacy = await rig.call('home_status', version=2)
        assert 'insight' not in legacy and 'weather' not in legacy
        legacy_job = (await rig.call('home_status_agent_job', version=1))['job']
        assert 'weather' not in legacy_job
        await rig.call('home_status_agent_result', version=1, denied=True,
                       jobId=legacy_job['id'], withProfile=COLD, withoutProfile=WAIT, screenOn=False)
        job = (await rig.call('home_status_agent_job', version=2))['job']
        assert job['weather']['temperatureC'] == 5 and job['id'] != legacy_job['id']
        await rig.call('home_status_agent_result', version=1, denied=True,
                       jobId=job['id'], withProfile=WAIT, withoutProfile=WAIT, screenOn=False)
        await rig.call('home_status_agent_result', version=2, denied=True, jobId=job['id'],
                       withProfile={'decision': 'show', 'reasons': ['wet_weather']}, withoutProfile=WAIT,
                       screenOn=False)
        assert await rig.call('home_status_agent_result', version=2, jobId=job['id'],
                              withProfile=COLD, withoutProfile=WAIT, screenOn=False) == {'recorded': True}
        snapshot = await rig.call('home_status', version=3)
        assert snapshot['insight'] == COLD | {'at': START.isoformat()}
        assert snapshot['weather'] == job['weather'] and snapshot['windowLabel'] == 'Fictional outside window'
        assert snapshot['nextCheckAt'] == (START + timedelta(minutes=30)).isoformat()
        assert snapshot['trend'][-1] == {'at': START.isoformat(), 'ppm': 596}
        admin = Connection()
        admin.user.is_admin = True
        report = await rig.call('home_status_agent_report', endpoint='frame', connection=admin)
        row, = report['rows']
        assert row['baselineDecision'] == 'skip' and row['weather'] == job['weather']
        rig.connection.user.permissions.check_entity = lambda entity, _: entity != WEATHER
        hidden = await rig.call('home_status', version=3)
        assert hidden['insight'] is None and hidden['weather'] is None

    asyncio.run(case())


def test_material_window_or_profile_change_invalidates_wait_or_skip_insight(bind, monkeypatch):
    monkeypatch.setattr(Store, 'async_save', save, raising=False)

    async def case():
        rig = await AgentRig(bind).start()
        first = (await rig.call('home_status_agent_job', version=2))['job']
        assert await rig.call('home_status_agent_result', version=2,
                              jobId=first['id'], withProfile=WAIT, withoutProfile=WAIT,
                              screenOn=False) == {'recorded': True}
        assert (await rig.call('home_status', version=3))['insight']
        rig.profile.revision += 1
        assert (await rig.call('home_status', version=3))['insight'] is None
        rig.now += timedelta(minutes=30)
        second = (await rig.call('home_status_agent_job', version=2))['job']
        assert await rig.call('home_status_agent_result', version=2,
                              jobId=second['id'], withProfile=WAIT, withoutProfile=WAIT,
                              screenOn=False) == {'recorded': True}
        assert (await rig.call('home_status', version=3))['insight']
        rig.window = 'tilted'
        assert (await rig.call('home_status', version=3))['insight'] is None

    asyncio.run(case())


@pytest.mark.parametrize(('window', 'ppm', 'baseline'), [
    ('closed', 1000, 'show'), ('closed', 999, 'skip'), ('tilted', 1100, 'skip'),
])
def test_baseline_repeats_the_mapped_threshold_rule(window, ppm, baseline):
    module = insights_module()
    assert module.threshold_decision({'ppm': ppm, 'thresholdPpm': 1000}, window) == baseline


def test_pm25_uses_mapping_label_unique_sources_freshness_and_normalized_units():
    read = insights_module().read_pm25
    entity = 'sensor.fictional_pm25'
    config = {'air': [{'metric': 'pm2_5', 'entity': entity, 'label': 'Fictional workshop'}]}
    states = {entity: ha_state('12.45', {'unit_of_measurement': 'ug/m3'})}
    assert read(config, START, states.get, lambda _: False) is None
    assert read(config, START + timedelta(hours=1), states.get, lambda _: True) is None
    assert read(config, START, states.get, lambda _: True) == {
        'value': 12.4, 'label': 'Fictional workshop', 'unit': 'µg/m³', 'observedAt': START.isoformat(),
    }
    ambiguous = {'air': [*config['air'], {'metric': 'pm2_5', 'entity': 'sensor.second', 'label': 'Second'}]}
    assert read(ambiguous, START, states.get, lambda _: True) is None
    states[entity].attributes['unit_of_measurement'] = 'ppm'
    assert read(config, START, states.get, lambda _: True) is None


def test_weather_changes_reject_old_job_and_keep_pm25_out_of_its_input(bind, monkeypatch):
    monkeypatch.setattr(Store, 'async_save', save, raising=False)

    async def case():
        rig = AgentRig(bind)
        rig.endpoint.update(display={'weather': WEATHER}, air=[
            {'entity': 'sensor.fictional_pm', 'metric': 'pm2_5', 'label': 'Fictional workshop'},
        ])
        rig.hass.states = {
            WEATHER: ha_state('rainy', {'temperature': 4, 'temperature_unit': '°C'}),
            'sensor.fictional_pm': ha_state('12', {'unit_of_measurement': 'µg/m³'}),
        }
        rig.connection.user.permissions.check_entity = lambda *_: True
        await rig.start()
        issued = (await rig.call('home_status_agent_job', version=2))['job']
        assert 'pm25' not in issued and 'pm25' not in issued['facts']
        rig.hass.states[WEATHER] = ha_state('sunny', {'temperature': 15, 'temperature_unit': '°C'})
        await rig.call('home_status_agent_result', version=2, jobId=issued['id'], denied=True,
                       withProfile=COLD, withoutProfile=WAIT, screenOn=False)
        current = (await rig.call('home_status_agent_job', version=2))['job']
        assert current['id'] != issued['id'] and current['weather']['condition'] == 'sunny'
        assert await rig.call('home_status_agent_result', version=2, jobId=current['id'],
                              withProfile=WAIT, withoutProfile=None, screenOn=False) == {'recorded': True}

    asyncio.run(case())
