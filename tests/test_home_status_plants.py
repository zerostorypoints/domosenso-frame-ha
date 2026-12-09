"""A plant trial needs concurrent daylight and a representative temperature series."""

from datetime import UTC, datetime, timedelta
from importlib import import_module
from zoneinfo import ZoneInfo

import pytest

from test_timer_api import api_rig

START = datetime(2026, 11, 20, 11, tzinfo=UTC)
END = START + timedelta(hours=48)


@pytest.mark.parametrize(('lux', 'low', 'gap', 'verdict'), [
    (260, 18, False, 'better'),
    (165, 18, False, 'similar'),
    (260, 14.9, False, 'too_cold'),
    (260, 18, True, 'insufficient'),
])
def test_trial_compares_the_same_hours_and_checks_temperature(lux, low, gap, verdict):
    api_rig()
    assess = import_module('timer_package.home_status_plants').assess
    values = [[], [], []]
    for index in range(48 * 4):
        time = START + timedelta(minutes=15 * index)
        values[0].append((time, 150))
        if not gap or index < 20:
            values[1].append((time, lux))
        values[2].append((time, low if index == 61 else 18))
    result = assess(START, END, ZoneInfo('Europe/Zurich'), values, 15)
    assert result['state'] == verdict
    if verdict != 'insufficient':
        assert (result['currentLux'], result['candidateLux'], result['minC']) == (150, lux, low)


def test_night_light_does_not_make_a_candidate_brighter():
    api_rig()
    assess = import_module('timer_package.home_status_plants').assess
    zone = ZoneInfo('Europe/Zurich')
    values = [[], [], []]
    for index in range(48 * 4):
        time = START + timedelta(minutes=15 * index)
        daytime = 8 <= time.astimezone(zone).hour < 16
        for rows, reading in zip(values, (150, 150 if daytime else 800, 18)):
            rows.append((time, reading))
    result = assess(START, END, zone, values, 15)
    assert result['state'] == 'similar'
    assert result['candidateLux'] == 150


def test_trial_keeps_its_window_across_reload_and_ignores_repeat_starts():
    import asyncio
    from types import SimpleNamespace

    api_rig()
    PlantTrial = import_module('timer_package.home_status_plants').PlantTrial
    zone = ZoneInfo('Europe/Zurich')
    config = {'current_lux': 'sensor.current', 'candidate_lux': 'sensor.candidate',
              'candidate_temperature': 'sensor.temperature', 'label': 'Example plant',
              'current_label': 'Kitchen', 'candidate_label': 'Hall', 'min_temperature_c': 15}
    series = [[], [], []]
    for index in range(48 * 4):
        time = START + timedelta(minutes=15 * index)
        for rows, value in zip(series, (150, 260, 18)):
            rows.append((time, value))

    async def run():
        stored, scheduled, reads = [], [], []

        async def save(data):
            stored.append(data)

        async def history(start, end, entities):
            reads.append((start, end))
            return series

        def schedule(complete, due):
            scheduled.append((complete, due))

        def state(entity):
            unit = '°C' if entity == 'sensor.temperature' else 'lx'
            return SimpleNamespace(state='18', last_updated=START, attributes={'unit_of_measurement': unit})

        store = SimpleNamespace(async_save=save)
        trial = PlantTrial(config, zone, store, state, history, schedule, {})
        starting, duplicate = await asyncio.gather(trial.request(START, 'start'), trial.request(START, 'start'))
        assert starting == duplicate
        assert len(stored) == 1
        assert scheduled[0][1] == END
        recovered = PlantTrial(config, zone, store, state, history, schedule, stored[-1])
        recovered.arm()
        assert scheduled[1][1] == END
        assert (await recovered.request(END - timedelta(seconds=1), 'read'))['state'] == 'measuring'
        assert not reads
        await scheduled[1][0](END)
        assert (await recovered.request(END + timedelta(hours=1), 'read'))['state'] == 'better'
        assert reads == [(START, END)]

    asyncio.run(run())
