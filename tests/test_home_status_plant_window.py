from datetime import datetime, timedelta, timezone
from importlib import import_module
from zoneinfo import ZoneInfo

from test_timer_api import api_rig


def study():
    api_rig()
    return import_module("timer_package.home_status_plant_window")


def test_selects_placed_pots_inside_the_room_by_distance_to_linked_sash():
    module = study()
    floor = {
        "rooms": [{"area_id": "room", "polygon": [[0, 0], [0, 6], [6, 6], [6, 0]]}],
        "openings": [{"kind": "window", "rooms": ["room", None], "at": [0, 2], "width": 2,
                      "entity": "binary_sensor.example_window"}],
        "points": [
            {"entity_id": "plant.near", "placed": True, "x": 2, "y": 3},
            {"entity_id": "plant.far", "placed": True, "x": 4, "y": 3},
            {"entity_id": "plant.outside", "placed": True, "x": -1, "y": 2},
            {"entity_id": "plant.unplaced", "placed": False, "x": 1, "y": 2},
        ],
    }
    dashboard = {"views": [{"cards": [{"type": "custom:floorplan-card", "plan": {"floors": [floor]}}]}]}
    assert module.nearby(dashboard, "binary_sensor.example_window", 3) == {"plant.near": 2.0}


def test_open_periods_are_matched_with_unique_closed_periods_and_cold_evidence():
    module = study()
    start = datetime(2026, 1, 1, 8, tzinfo=timezone.utc)
    contacts, outside, pots = [(start, "off")], [], []
    for day in range(1, 7):
        t = start + timedelta(days=day)
        if day % 2:
            contacts += [(t, "on"), (t + timedelta(minutes=25), "off")]
        outside.append((t - timedelta(minutes=1), 4.0))
        pots += [(t - timedelta(minutes=1), 16.0),
                 (t + timedelta(minutes=20), 13.0 if day % 2 else 15.5)]
    args = (contacts, outside, pots, start+timedelta(days=7), ZoneInfo("UTC"), 15)
    result = module.compare(*args)
    assert result["episodes"] == result["pairs"] == 3
    assert result["deltaC"] == -2.5 and result["outsideMinC"] == result["outsideMaxC"] == 4
    assert result["actionable"] is True


def test_short_or_unknown_openings_cannot_be_used_as_evidence():
    module = study()
    now = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
    contacts = [(now-timedelta(hours=1), "off"), (now, "on"), (now+timedelta(minutes=10), None)]
    result = module.compare(contacts, [(now, 4)], [(now, 16), (now+timedelta(minutes=20), 13)],
                            now+timedelta(hours=1), ZoneInfo("UTC"), 15)
    assert result["pairs"] == 0 and not result["actionable"]


def test_only_version_two_may_choose_a_grounded_draft_action():
    import asyncio
    from types import SimpleNamespace

    api_rig()
    audit = import_module("timer_package.home_status_plant_audit")
    now = datetime(2026, 1, 8, 12, tzinfo=timezone.utc)
    context = {"label": "Example sash", "distanceM": 1.5, "episodes": 3, "pairs": 3,
               "deltaC": -2, "outsideMinC": 1, "outsideMaxC": 5, "actionable": True}
    inventory = {"plant.fern": {
        "name": "Fern", "room": "Loggia", "species": "Example fern", "care": "Keep warm",
        "coldLimit": 15, "soil": 30, "soilLow": False, "lightLow": False,
        "sensors": ["sensor.light", "sensor.probe", "sensor.soil"],
    }}

    async def save(_data):
        pass

    async def exercise():
        hass = SimpleNamespace(config=SimpleNamespace(time_zone="UTC"))
        runtime = audit.PlantAudit(hass, {}, SimpleNamespace(async_save=save), {}, None)
        runtime.jobs = audit.build_jobs(inventory, {}, [], [], {"plant.fern": context})
        for version in (1, 2):
            when = now + timedelta(seconds=(version - 1) * 76)
            job = (await runtime.next_job(when, "paired", lambda _: True, version))["job"]
            picks = {option["code"] for option in job["options"]}
            assert ("draft" in picks) is ("window" in job["plant"]) is (version == 2)
        await runtime.submit(when, "paired", lambda _: True, job["id"], "draft", 2)
        assert runtime.snapshot(when, lambda _: True, 2)["rows"][0]["window"] == context
        old = runtime.snapshot(when, lambda _: True, 1)["rows"][0]
        assert old["action"] == "keep" and "window" not in old

    asyncio.run(exercise())
