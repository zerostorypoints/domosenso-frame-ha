"""Tests for bounded assistant date selection without HA."""
import importlib
import sys
import types
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

pkg = types.ModuleType('calendar_test_package')
pkg.__path__ = [str(Path(__file__).parents[1] / 'custom_components/domosenso_frame')]
sys.modules[pkg.__name__] = pkg
module = importlib.import_module(pkg.__name__ + '.assistant_data')


def test_local_calendar_window_crosses_dst_with_local_midnights():
    start, end = module.calendar_window({'period': 'next_7_days'}, date(2026, 10, 24), ZoneInfo('Europe/Zurich'))
    assert start.isoformat() == '2026-10-24T00:00:00+02:00'
    assert end.isoformat() == '2026-10-31T00:00:00+01:00'


def test_dates_and_arguments_are_bounded():
    tz = ZoneInfo('UTC')
    today = date(2026, 10, 31)
    for args in ({'date': '2026-11-07'}, {'date': '2026-10-30'}, {'period': 'today', 'date': '2026-10-31'}, {'service': 'turn_on'}, {'nextOnly': 1}):
        with pytest.raises(ValueError):
            module.calendar_window(args, today, tz)
    assert module.calendar_window({'date': '2026-11-06', 'nextOnly': True}, today, tz)[0].date() == date(2026, 11, 6)


@pytest.mark.parametrize("stage", ["after_selection", "during_read", "later_read"])
def test_revoked_air_source_leaves_no_fact_evidence_or_summary(stage):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    dust, co2 = "sensor.desk_pm", "sensor.window_co2"
    endpoint = {"id": "wall", "air": [
        {"label": "Desk", "entity": dust, "metric": "pm2_5"},
        {"label": "Window", "entity": co2, "metric": "co2"},
    ]}
    allowed = {dust, co2}

    def state(entity):
        assert entity in allowed
        if (stage == "during_read" and entity == dust) or (stage == "later_read" and entity == co2):
            allowed.discard(dust)
        return types.SimpleNamespace(state="33" if entity == dust else "711", last_reported=now,
                                     attributes={"unit_of_measurement": "µg/m³" if entity == dust else "ppm"})

    engine = module.Runtime("0123456789abcdef0123456789abcdef", state, allowed.__contains__,
                            lambda: now, verified_source=lambda _: True)
    subjects = engine._air(endpoint)
    assert len(subjects) == 2
    if stage == "after_selection":
        allowed.remove(dust)
    answer = engine._air_answer(subjects, "climate-air.air_readings")
    assert answer == engine.query(endpoint, "climate-air.air_readings", 1, "air.v1", {})
    assert [row["value"] for row in answer["facts"]] == [711]
    assert len(answer["evidence"]) == answer["coverage"]["eligible"] == 1
    allowed.clear()
    empty = engine._air_answer(subjects, "climate-air.air_readings")
    assert empty["availability"] == "unavailable"
    assert not empty["facts"] and not empty["evidence"] and not empty["limitations"]
