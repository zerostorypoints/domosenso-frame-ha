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


@pytest.mark.parametrize("change", ["replace", "remove", "deny", "threshold", "conflict"])
def test_air_final_dependencies_after_other_reads(change):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    desk, window, light, high = "sensor.desk", "sensor.window", "light.lamp", "input_number.high"
    allowed = {desk, window, light, high}
    room = {"key":"desk", "kind":"room", "roomKey":"old", "roomLabel":"Old",
            "label":"Desk", "fields":{"co2":{"entity":desk}}}
    endpoint = {"id":"wall", "assistant":{"subjects":[room]},
                "studio":{"lights":[{"entity":light, "label":"Lamp"}]}}
    if change != "replace":
        endpoint["assistant"]["subjects"].append(
            {"key":"window","kind":"room","label":"Window","fields":{"co2":{"entity":window}}})
    policies = [{"entity":eid, "metric":"co2", "unit":"ppm", "levels":[800,1200],
                 "higher_is_better":False, "helpers":{"high":high} if eid == desk else {}}
                for eid in (desk, window)]

    def state(entity):
        assert entity in allowed
        if entity == light:
            if change == "replace":
                room.update(label="New", roomKey="new", roomLabel="New", fields={"co2":{"entity":window}})
            elif change == "remove":
                endpoint["assistant"]["subjects"] = [s for s in endpoint["assistant"]["subjects"] if s != room]
            elif change == "deny":
                allowed.discard(desk)
            elif change == "threshold":
                allowed.discard(high)
        if change == "conflict" and entity == window:
            allowed.discard(high)
        value = "unavailable" if change in ("remove","deny") and entity == desk else "700"
        return types.SimpleNamespace(state=value, last_reported=now, attributes={"unit_of_measurement":"ppm"})

    engine = module.Runtime("0123456789abcdef0123456789abcdef", state, allowed.__contains__,
                            lambda:now, verified_source=lambda _:True,
                            artifacts={"ramka":{"bindings":{"policies":policies, "subjects":[]}}})
    if change == "conflict":
        def query():
            return engine.query(endpoint, "climate-air.air_assessment", 1, "air.v1", {})
        answer = query()
        assert high not in allowed
        assert answer["limitations"] == ["missing_policy"]
        assert answer == query()
        return

    def discover():
        supported = [{"queryType":"air-query.v1","answerType":"air.v1"},
                     {"queryType":"light-query.v1","answerType":"lights.v1"}]
        return [r for r in engine.capabilities(endpoint, supported) if r["answerType"] == "air.v1"]

    results = discover()
    if change == "replace":
        assert room["label"] == "New"
        assert not results
    else:
        assert len(results) == 2
        assert results == discover()


@pytest.mark.parametrize("when", ["before_assessment", "during_assessment", "inline"])
def test_discovery_drops_removed_policy_and_stops_reading_its_sources(when):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    desk, window, high = "sensor.desk", "sensor.window", "input_number.high"
    allowed = {desk, window, high}
    endpoint = {"id":"wall","air":[{"entity":eid,"label":eid,"metric":"co2"} for eid in (desk,window)]}
    artifacts = {}
    if when == "inline":
        endpoint["air"][0]["policy"] = {"higher_is_better":False, "levels":[[800,"good"],[1200,"raised"],[None,"high"]]}
    else:
        policy = {"entity":desk,"metric":"co2","unit":"ppm","higher_is_better":False,
                  "levels":[800,1200],"helpers":{"high":high}}
        artifacts["ramka"] = {"bindings":{"policies":[policy],"subjects":[]}}
    reads = []

    def state(entity):
        reads.append(entity)
        if entity == desk and reads.count(desk) == (2 if when == "during_assessment" else 1):
            if when == "inline":
                allowed.remove(desk)
            else:
                endpoint["air"].pop(0)
        return types.SimpleNamespace(state="700", last_reported=now, attributes={"unit_of_measurement":"ppm"})

    engine = module.Runtime("0123456789abcdef0123456789abcdef", state, allowed.__contains__,
                            lambda:now, verified_source=lambda _:True, artifacts=artifacts)
    supported = [{"queryType":"air-query.v1","answerType":"air.v1"}]
    first = engine.capabilities(endpoint, supported)
    assert reads.count(desk) == (2 if when == "during_assessment" else 1)
    assert high not in reads
    assert first == engine.capabilities(endpoint, supported)


def test_discovery_does_not_reauthorize_every_other_room_for_each_sample():
    from datetime import datetime, timezone

    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    endpoint = {"id":"wall","air":[{"entity":f"sensor.room_{i}","label":str(i),"metric":"co2"}
                                    for i in range(16)]}
    checks = []

    def permit(entity):
        checks.append(entity)
        return True

    engine = module.Runtime("0123456789abcdef0123456789abcdef", lambda _:None, permit, lambda:now)
    results = engine.capabilities(endpoint,[{"queryType":"air-query.v1","answerType":"air.v1"}])
    assert len(results[0]["subjects"]) == len(endpoint["air"])
    assert len(checks) <= 8 * len(endpoint["air"])


@pytest.mark.parametrize("metric,declared,reported,wire,levels", [
    ("pm2_5", "µg/m³", "μg/m³", "µg/m³", [15,35]),
    ("pm2_5", "µg/m³", "µg/m3", "µg/m³", [15,35]),
    ("score", "/100", "%", "%", [80,60]),
])
def test_equivalent_air_units_match_exact_source_policy_and_keep_helper_guards(metric,declared,reported,wire,levels):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    eid, helper = "sensor.air", "input_number.fair"
    endpoint = {"id":"wall","air":[{"entity":eid,"label":"Desk","metric":metric}]}
    policy = {"entity":eid, "metric":metric, "unit":declared, "levels":levels,
              "higher_is_better":metric=="score","helpers":{"fair":helper}}
    allowed = {eid,helper}
    sample = types.SimpleNamespace(state="70" if metric=="score" else "27",last_reported=now,
                                   attributes={"unit_of_measurement":reported})
    later = "sensor.later"

    def state(entity):
        assert entity in allowed
        if entity == later:
            allowed.discard(helper)
            return sample
        return sample if entity == eid else types.SimpleNamespace(state=str(levels[0]))
    engine = module.Runtime("0123456789abcdef0123456789abcdef", state, allowed.__contains__,
                            lambda:now, verified_source=lambda _:True,
                            artifacts={"ramka":{"bindings":{"policies":[policy],"subjects":[]}}})
    def ask():
        return engine.query(endpoint,"climate-air.air_assessment",1,"air.v1",{})
    fact, = ask()["facts"]
    assert (fact["unit"],fact["assessment"]) == (wire,"raised")
    assert sample.attributes["unit_of_measurement"] == reported
    policy["entity"] = "sensor.other"
    assert ask()["limitations"] == ["missing_policy"]
    policy["entity"] = eid
    allowed.remove(helper)
    assert ask()["limitations"] == ["missing_policy"]
    sample.attributes["unit_of_measurement"] = "ppb"
    assert ask()["limitations"] == ["invalid_unit"]

    # Matching the policy and tracking its dependencies must use the same unit aliases.
    sample.attributes["unit_of_measurement"] = reported
    allowed.update({helper, later})
    endpoint["air"].append({"entity":later, "label":"Window", "metric":metric})
    answer = ask()
    assert helper not in allowed
    assert len(answer["facts"]) == 2
    assert all(f["assessment"] == "unknown" and f["value"] is None for f in answer["facts"])
    assert not any("policy" in item for item in answer["evidence"])
    assert answer["coverage"]["evaluated"] == 0
    assert "missing_policy" in answer["limitations"]
