import importlib
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

pkg = types.ModuleType('listeners_package')
pkg.__path__ = [str(Path(__file__).parents[1] / 'custom_components/domosenso_frame')]
sys.modules[pkg.__name__] = pkg
mod = importlib.import_module('listeners_package.listeners')
compute, targets, to_room, validate = mod.compute, mod.targets, mod.to_room, mod.validate

POSE = {'x_m': 2.3, 'y_m': 0.2, 'rotation_deg': 0, 'mirror_x': False}
ROOM = {'widthM': 4.6, 'lengthM': 6.2, 'placements': [{'role': 'listening', 'xM': 2.3, 'yM': 5.3, 'rotationDeg': None}]}
CONFIG = {'targets': [{'x': f'sensor.b_target_{n}_x', 'y': f'sensor.b_target_{n}_y'} for n in (1, 2, 3)]}
CONFIG_WITH_POSE = {**CONFIG, 'pose': POSE, 'zone': {'width_m': 2.4, 'depth_m': 1.2}, 'spot_radius_m': 0.5}

def fake_states(values):
    return SimpleNamespace(get=lambda eid: SimpleNamespace(state=values[eid]) if eid in values else None)

def test_straight_ahead_maps_onto_room_y():
    assert to_room((0.0, 3.0), POSE) == pytest.approx((2.3, 3.2))

def test_right_of_radar_is_plus_x_at_zero_rotation():
    assert to_room((0.5, 3.0), POSE) == pytest.approx((2.8, 3.2))

def test_rotation_90_turns_forward_onto_plus_x():
    assert to_room((0.0, 1.0), {**POSE, 'rotation_deg': 90}) == pytest.approx((3.3, 0.2))

def test_mirror_x_flips_lateral_axis():
    assert to_room((0.5, 3.0), {**POSE, 'mirror_x': True}) == pytest.approx((1.8, 3.2))

def test_empty_and_unavailable_targets_are_dropped():
    states = fake_states({'sensor.b_target_1_x': '0', 'sensor.b_target_1_y': '0',
                          'sensor.b_target_2_x': 'unavailable', 'sensor.b_target_2_y': '1200',
                          'sensor.b_target_3_x': '150', 'sensor.b_target_3_y': '5100'})
    assert targets(states, CONFIG) == [pytest.approx((0.15, 5.1))]

def test_missing_entity_and_non_numeric_dropped():
    states = fake_states({'sensor.b_target_1_x': 'abc', 'sensor.b_target_1_y': '10', 'sensor.b_target_2_x': 'nan', 'sensor.b_target_2_y': '5'})
    assert targets(states, CONFIG) == []

def test_two_on_sofa_one_in_spot():
    r = compute([(0.0, 5.1), (-0.7, 5.1)], CONFIG_WITH_POSE, ROOM)
    assert r['count'] == 2 and r['in_spot'] == 1
    assert [p['distance_to_spot_m'] for p in r['people']] == pytest.approx([0.0, 0.70], abs=0.01)

def test_person_outside_zone_not_counted():
    assert compute([(0.0, 2.0)], CONFIG_WITH_POSE, ROOM)['count'] == 0

def test_without_room_counts_in_radar_zone_and_has_no_positions():
    r = compute([(0.0, 5.1)], {**CONFIG, 'radar_zone': {'x_min_mm': -1200, 'x_max_mm': 1200, 'y_min_mm': 4500, 'y_max_mm': 5700}}, None)
    assert r == {'count': 1, 'in_spot': None, 'people': None}

def test_without_room_or_zone_counts_all():
    assert compute([(0.0, 1.0), (1.0, 2.0)], CONFIG, None)['count'] == 2

def test_validate_defaults_and_errors():
    v = validate({'targets': [{'x': 'sensor.a', 'y': 'sensor.b'}]})
    assert v['spot_radius_m'] == 0.5 and v['zone'] == {'width_m': 2.4, 'depth_m': 1.2}
    assert validate({**CONFIG, 'pose': {'x_m': 1, 'y_m': 2, 'rotation_deg': 0}})['pose']['mirror_x'] is False
    for bad in ({}, {'targets': []}, {'targets': [{'x': 'sensor.a'}] }, {'targets': [{'x': 'sensor.a', 'y': 'bad'}]},
                {'targets': [{'x': 'sensor.a', 'y': 'sensor.b'}] * 4}, {**CONFIG, 'bogus': 1},
                {**CONFIG, 'spot_radius_m': 0}, {**CONFIG, 'pose': {'x_m': 1}},
                {**CONFIG, 'radar_zone': {'x_min_mm': 5, 'x_max_mm': 1, 'y_min_mm': 0, 'y_max_mm': 1}}, 'x'):
        with pytest.raises(ValueError):
            validate(bad)

def test_validate_non_dict_zone_raises_value_error():
    for bad in ([1], 3, 'x', [], 0):
        with pytest.raises(ValueError):
            validate({**CONFIG, 'zone': bad})
    for key in ('pose', 'radar_zone'):
        with pytest.raises(ValueError):
            validate({**CONFIG, key: [1]})
    with pytest.raises(ValueError):
        validate({'targets': [[1]]})

def test_partial_zone_takes_default_depth():
    assert validate({**CONFIG, 'zone': {'width_m': 3}})['zone'] == {'width_m': 3.0, 'depth_m': 1.2}
