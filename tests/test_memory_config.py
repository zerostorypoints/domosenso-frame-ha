from test_controls import module
import pytest


def test_options_round_trip_and_no_implicit_access():
    onboarding = module("onboarding")
    cfg = {
        "enabled": True,
        "sources": [dict(key="air", co2="sensor.room", window="binary_sensor.win")],
    }
    plain = {"id": "hall"}
    merged = onboarding.endpoint_with_options(plain, {"home_memory": cfg})
    assert merged["home_memory"] == cfg
    normalize = module("memory_config").normalize
    assert not normalize([plain])["hall"].enabled
    assert normalize([merged])["hall"].reader_user_ids == ()
    assert onboarding.endpoint_with_options(merged, {})["home_memory"] == cfg
    assert not normalize([dict(merged, home_memory={"enabled": False})])["hall"].enabled
    other = dict(merged, id="other")
    assert len(normalize([merged, other])) == 2
    for change in [
        dict(key="alias"),
        dict(co2="sensor.another"),
        dict(open="off"),
        dict(window="light.kitchen"),
        dict(co2="not a sensor"),
    ]:
        with pytest.raises(ValueError):
            normalize(
                [
                    merged,
                    dict(
                        other,
                        home_memory=dict(
                            cfg, sources=[dict(cfg["sources"][0], **change)]
                        ),
                    ),
                ]
            )
