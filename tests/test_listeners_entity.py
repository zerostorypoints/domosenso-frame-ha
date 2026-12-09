"""Listeners sensor controller and bars: schema, using fakes (no Home Assistant needed)."""
import importlib
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

pkg = types.ModuleType('listeners_entity_package')
pkg.__path__ = [str(Path(__file__).parents[1] / 'custom_components/domosenso_frame')]
sys.modules[pkg.__name__] = pkg
sensor = importlib.import_module('listeners_entity_package.sensor')
bar_config = importlib.import_module('listeners_entity_package.bar_config')

NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
POSE = {'x_m': 2.3, 'y_m': 0.2, 'rotation_deg': 0, 'mirror_x': False}
TARGETS = [{'x': f'sensor.bar_target_{n}_x', 'y': f'sensor.bar_target_{n}_y'} for n in (1, 2, 3)]
BAR = {'id': 'living', 'node': 'bar-node', 'player': 'media_player.living_room',
       'listeners': {'targets': TARGETS, 'pose': POSE, 'spot_radius_m': 0.5,
                     'radar_zone': {'x_min_mm': -1200, 'x_max_mm': 1200, 'y_min_mm': 4500, 'y_max_mm': 5700}}}


def room_payload(valid_until):
    return {'stale': False, 'validUntil': valid_until.isoformat(), 'snapshot': {
        'version': 1, 'revision': 'r1', 'system': {'id': 's', 'name': 'Sys', 'components': [], 'rack': []},
        'room': {'name': 'Room', 'widthM': 4.6, 'lengthM': 6.2, 'heightM': None, 'placements': [
            {'role': 'listening', 'xM': 2.3, 'yM': 5.3, 'rotationDeg': None}]}}}


class Rig:
    def __init__(self, bar=BAR, provider='ok'):
        self.values = {}
        self.writes = []
        self.timers = []
        self.t = 0.0
        self.provider_result = room_payload(NOW + timedelta(hours=1)) if provider == 'ok' else provider
        states = SimpleNamespace(get=lambda eid: SimpleNamespace(state=self.values[eid]) if eid in self.values else None)
        self.ctl = sensor.Listeners(
            [bar_config.validate(bar)], states, lambda *a: self.writes.append(a), self.later, lambda: self.t,
            lambda player: self.provider_result, lambda: NOW)

    def later(self, delay, fn):
        entry = [self.t + delay, fn, False]
        self.timers.append(entry)
        def cancel():
            entry[2] = True
        return cancel

    def advance(self, seconds):
        self.t += seconds
        for entry in sorted(self.timers, key=lambda e: e[0]):
            if entry[0] <= self.t and not entry[2]:
                entry[2] = True
                entry[1]()

    def target(self, n, x, y):
        self.values[f'sensor.bar_target_{n}_x'] = x
        self.values[f'sensor.bar_target_{n}_y'] = y


def test_listeners_entity_counts_two():
    rig = Rig()
    rig.target(1, '0', '5300')
    rig.target(2, '800', '5500')
    rig.target(3, '0', '0')
    rig.ctl.refresh('living')
    entity, state, attrs = rig.writes[-1]
    assert entity == 'sensor.living_listeners'
    assert state == 2
    assert attrs['in_spot'] == 1
    assert len(attrs['people']) == 2
    assert attrs['updated']


def test_listeners_rate_limited_to_two_per_second():
    rig = Rig()
    rig.target(1, '0', '5300')
    rig.target(2, '0', '0')
    rig.target(3, '0', '0')
    for step in range(10):
        rig.target(1, str(step), '5300')
        rig.ctl.refresh('living')
        rig.advance(0.09)
    rig.target(2, '100', '5300')
    rig.ctl.refresh('living')
    assert len(rig.writes) <= 2
    rig.advance(1.0)
    assert len(rig.writes) <= 3
    assert rig.writes[-1][1] == 2


def test_listeners_snapshot_expired_drops_positions():
    rig = Rig(provider=room_payload(NOW - timedelta(seconds=1)))
    rig.target(1, '0', '5300')
    rig.target(2, '0', '0')
    rig.target(3, '0', '0')
    rig.ctl.refresh('living')
    _, state, attrs = rig.writes[-1]
    assert state == 1
    assert 'people' not in attrs and attrs['in_spot'] is None


def test_provider_failure_means_no_room():
    rig = Rig(provider=None)
    rig.target(1, '0', '5300')
    rig.ctl.refresh('living')
    assert 'people' not in rig.writes[-1][2]


def test_unavailable_when_every_target_unavailable():
    rig = Rig()
    for n in (1, 2, 3):
        rig.target(n, 'unavailable', 'unavailable')
    rig.ctl.refresh('living')
    assert rig.writes[-1][1] == 'unavailable'


def test_periodic_recompute_picks_up_snapshot_expiry():
    rig = Rig()
    rig.target(1, '0', '5300')
    rig.ctl.refresh('living')
    assert 'people' in rig.writes[-1][2]
    rig.provider_result = None
    rig.ctl.start_periodic()
    rig.advance(61)
    assert 'people' not in rig.writes[-1][2]


def test_no_write_when_nothing_changed():
    rig = Rig()
    rig.target(1, '0', '5300')
    rig.ctl.refresh('living')
    rig.advance(1.0)
    rig.ctl.refresh('living')
    rig.ctl.start_periodic()
    rig.advance(61)
    assert len(rig.writes) == 1


def test_jitter_below_five_cm_is_not_written():
    rig = Rig()
    rig.target(1, '0', '5300')
    rig.ctl.refresh('living')
    rig.advance(1.0)
    rig.target(1, '12', '5306')
    rig.ctl.refresh('living')
    assert len(rig.writes) == 1
    rig.advance(1.0)
    rig.target(1, '300', '5300')
    rig.ctl.refresh('living')
    assert len(rig.writes) == 2


def test_entities_follow_targets():
    assert sensor.watched(bar_config.validate(BAR)) == {t[k] for t in TARGETS for k in 'xy'}


def test_bars_schema_rejects_unknown_key():
    with pytest.raises(ValueError):
        bar_config.validate({**BAR, 'bogus': 1})


def test_bars_schema_defaults_and_validation():
    bar = bar_config.validate({'id': 'a', 'node': 'n', 'player': 'media_player.x'})
    assert bar['volume'] == {'ceiling': 60, 'max_gesture': 10, 'step': 1}
    assert bar['screen'] == {'dim_level': 40, 'wake_s': 30, 'off_hold_s': 120}
    assert bar['dwell'] == {'component_s': 3, 'overview_s': 4}
    for bad in ({'id': 'Bad Id'}, {'player': 'sensor.x'}, {'volume': {'ceiling': 101}},
                {'lang': 'fr'}, {'details': ['light.x']}, {'listeners': {'targets': []}},
                {'volume': {'nope': 1}}, {'readings': {'amp': 'sensor.x'}}):
        with pytest.raises(ValueError):
            bar_config.validate({'id': 'a', 'node': 'n', 'player': 'media_player.x', **bad})
    with pytest.raises(ValueError):
        bar_config.validate({'id': 'a', 'node': 'n'})
