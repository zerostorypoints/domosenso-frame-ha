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


@pytest.mark.parametrize("request_kind", ["query", "discovery"])
@pytest.mark.parametrize("revoke", ["mapping", "permission"])
def test_air_rechecks_live_endpoint_and_discovery_after_reads(request_kind, revoke):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    key = "sensor.desk_pm"
    endpoint = {"id":"wall", "air":[{"entity":key, "label":"Desk", "metric":"pm2_5"}]}
    allowed = {key}

    def state(entity):
        assert entity in allowed
        if revoke == "mapping":
            endpoint["air"].clear()
        else:
            allowed.clear()
        return types.SimpleNamespace(state="33", last_reported=now, attributes={"unit_of_measurement":"µg/m³"})

    engine = module.Runtime("0123456789abcdef0123456789abcdef", state, allowed.__contains__,
                            lambda:now, verified_source=lambda _:True)
    if request_kind == "discovery":
        assert engine.capabilities(endpoint, [{"queryType":"air-query.v1", "answerType":"air.v1"}]) == []
    else:
        answer = engine.query(endpoint, "climate-air.air_readings", 1, "air.v1", {})
        assert not answer["facts"] and not answer["evidence"]
        assert answer["coverage"]["eligible"] == 0


@pytest.mark.parametrize("stage", ["during_first", "during_second", "later_source"])
def test_revoked_threshold_is_neither_read_nor_returned(stage):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    key, other = "sensor.desk", "sensor.window"
    low, high = "input_number.low", "input_number.high"
    endpoint = {"id":"wall","air":[{"entity":eid,"label":eid,"metric":"co2"} for eid in (key,other)]}
    policy = {"entity":key, "metric":"co2","unit":"ppm","higher_is_better":False,"levels":[800,1200],
              "helpers":{"raised":low,"high":high}}
    allowed = {key,other,low,high}

    def state(entity):
        assert entity in allowed
        if entity == {"during_first":low, "during_second":high, "later_source":other}[stage]:
            allowed.discard(high)
        return types.SimpleNamespace(state={low:"800",high:"1200"}.get(entity,"1100"),last_reported=now,
                                     attributes={"unit_of_measurement":"ppm"})

    engine = module.Runtime("0123456789abcdef0123456789abcdef", state, allowed.__contains__,
                            lambda:now, verified_source=lambda _:True,
                            artifacts={"ramka":{"bindings":{"policies":[policy], "subjects":[]}}})
    answer = engine.query(endpoint, "climate-air.air_assessment", 1, "air.v1", {})
    assert all(f["assessment"] == "unknown" and f["value"] is None for f in answer["facts"])
    assert not any("policy" in item for item in answer["evidence"])
    assert answer["coverage"]["evaluated"] == 0
    assert "missing_policy" in answer["limitations"]
