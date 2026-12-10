"""Bar runtime: protocol, input events and screen state, using fakes (no Home Assistant needed)."""
import asyncio
import importlib
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

pkg = types.ModuleType('bar_runtime_package')
pkg.__path__ = [str(Path(__file__).parents[1] / 'custom_components/domosenso_frame')]
sys.modules[pkg.__name__] = pkg
runtime = importlib.import_module('bar_runtime_package.bar_runtime')
bar_config = importlib.import_module('bar_runtime_package.bar_config')
screen_mode, guard_volume, BarRuntime = runtime.screen_mode, runtime.guard_volume, runtime.BarRuntime

NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
PLAYER = 'media_player.living_room'
LISTENERS = 'sensor.living_listeners'
BAR = {'id': 'living', 'node': 'bar-node', 'player': PLAYER, 'quality': 'sensor.bar_quality',
       'volume': {'ceiling': 60, 'max_gesture': 10, 'step': 2},
       'screen': {'dim_level': 20, 'wake_s': 30, 'off_hold_s': 120}}
WITH_LISTENERS = {**BAR, 'listeners': {
    'targets': [{'x': 'sensor.t_x', 'y': 'sensor.t_y'}],
    'pose': {'x_m': 2.3, 'y_m': 0.2, 'rotation_deg': 0, 'mirror_x': False}, 'spot_radius_m': 0.5,
    'radar_zone': {'x_min_mm': -1200, 'x_max_mm': 1200, 'y_min_mm': 4500, 'y_max_mm': 5700}}}


def test_screen_on_while_playing(): assert screen_mode('playing', 0, 10.0, 500.0, 120) == 'on'
def test_screen_stays_on_while_buffering_between_tracks(): assert screen_mode('buffering', None, None, 0.0, 120) == 'on'
def test_screen_dim_when_idle_and_someone_sits(): assert screen_mode('paused', 1, None, 0.0, 120) == 'dim'
def test_screen_stays_dim_within_hold(): assert screen_mode('idle', 0, 100.0, 219.0, 120) == 'dim'
def test_screen_off_after_hold(): assert screen_mode('idle', 0, 100.0, 220.0, 120) == 'off'
def test_screen_without_listeners_follows_player(): assert screen_mode('idle', None, None, 0.0, 120) == 'off'
def test_volume_clamped_to_ceiling(): assert guard_volume(80, 55, 60, 10) == 60
def test_volume_limited_per_gesture(): assert guard_volume(50, 20, 60, 10) == 30
def test_volume_down_not_limited_by_ceiling(): assert guard_volume(5, 70, 60, 10) == 60
def test_volume_up_above_ceiling_never_lowers(): assert guard_volume(90, 70, 60, 10) == 70


class Rig:
    def __init__(self, bar=BAR, projection=True):
        self.calls = []
        self.timers = []
        self.t = 1000.0
        self.entities = {}
        self.provider_result = self.room_payload() if projection else None
        states = SimpleNamespace(get=lambda eid: self.entities.get(eid))
        self.rt = BarRuntime(
            bar_config.validate(bar),
            call_service=lambda d, s, data: self.calls.append((d, s, data)),
            states=states, later=self.later, clock=lambda: self.t, provider=lambda p: self.provider_result,
            now=lambda: NOW, language='pl')
        self.rt.start()

    def room_payload(self, name='Sys'):
        return {'stale': False, 'validUntil': (NOW + timedelta(hours=1)).isoformat(), 'snapshot': {
            'version': 1, 'revision': 'r1', 'system': {'id': 's', 'name': name, 'components': [], 'rack': []}, 'room': None}}

    def later(self, delay, fn):
        entry = [self.t + delay, fn, False]
        self.timers.append(entry)
        def cancel():
            entry[2] = True
        return cancel

    def advance(self, seconds):
        for _ in range(int(seconds * 4)):
            self.t += 0.25
            for entry in sorted(self.timers, key=lambda e: e[0]):
                if entry[0] <= self.t and not entry[2]:
                    entry[2] = True
                    entry[1]()

    def player(self, state='idle', **attrs):
        self.entities[PLAYER] = SimpleNamespace(state=state, attributes=attrs)

    def event(self, kind, target=None, value=None, bar='living'):
        self.rt.on_event({'bar': bar, 'kind': kind, 'target': target, 'value': value})

    def services(self, name=None):
        return [(s, d) for _, s, d in self.calls if name is None or s.endswith(name)]


def test_hello_resends_model_settings_values_and_screen():
    rig = Rig()
    rig.player('idle')
    rig.event('hello')
    assert [s for s, _ in rig.services()] == [
        'bar_node_bar_set_model', 'bar_node_bar_set_settings', 'bar_node_bar_set_values', 'bar_node_bar_set_screen']
    data = dict(rig.services())
    assert json.loads(data['bar_node_bar_set_model']['model'])['lang'] == 'pl'
    assert json.loads(data['bar_node_bar_set_settings']['settings']) == {
        'v': 1, 'dim_level': 20, 'wake_s': 30, 'off_hold_s': 120, 'volume_step': 2, 'max_gesture': 10,
        'ceiling': 60, 'component_s': 3, 'overview_s': 4}
    assert json.loads(data['bar_node_bar_set_values']['values'])['player']['state'] == 'idle'
    assert data['bar_node_bar_set_screen'] == {'mode': 'off'}
    assert all(d == 'esphome' for d, _, _ in rig.calls)


def test_hello_always_resends_even_when_unchanged():
    rig = Rig()
    rig.player('idle')
    rig.event('hello')
    rig.event('hello')
    assert len(rig.services()) == 8


def test_tap_play_calls_media_play_pause():
    rig = Rig()
    rig.event('tap', 'play')
    assert rig.calls == [('media_player', 'media_play_pause', {'entity_id': PLAYER})]


def test_tap_next_prev():
    rig = Rig()
    rig.event('tap', 'next')
    rig.event('tap', 'prev')
    rig.event('tap', 'page')
    assert [(d, s) for d, s, _ in rig.calls] == [('media_player', 'media_next_track'), ('media_player', 'media_previous_track')]


def test_volume_event_calls_volume_set_with_guard():
    rig = Rig()
    rig.player('playing', volume_level=0.55)
    rig.event('volume', None, 80)
    assert rig.calls == [('media_player', 'volume_set', {'entity_id': PLAYER, 'volume_level': 0.6})]


def test_volume_without_current_level_counts_zero():
    rig = Rig()
    rig.event('volume', None, 50)
    assert rig.calls[0][2]['volume_level'] == 0.1


def test_event_from_other_node_ignored():
    rig = Rig()
    rig.event('tap', 'play', bar='other')
    rig.event('hello', bar='other')
    assert rig.calls == []


def test_values_pushed_only_when_changed():
    rig = Rig()
    rig.player('idle')
    rig.rt.entity_changed(PLAYER)
    assert len(rig.services('set_values')) == 1
    rig.advance(1)
    rig.rt.entity_changed(PLAYER)
    assert len(rig.services('set_values')) == 1
    rig.player('playing', media_title='Song')
    rig.rt.entity_changed(PLAYER)
    assert len(rig.services('set_values')) == 2


def test_values_throttled_with_trailing_push():
    rig = Rig()
    rig.player('idle')
    rig.rt.entity_changed(PLAYER)
    rig.player('playing', media_title='A')
    rig.rt.entity_changed(PLAYER)
    rig.player('playing', media_title='B')
    rig.rt.entity_changed(PLAYER)
    assert len(rig.services('set_values')) == 1
    rig.advance(0.5)
    values = rig.services('set_values')
    assert len(values) == 2 and json.loads(values[1][1]['values'])['player']['title'] == 'B'


def test_screen_sent_only_on_change():
    rig = Rig()
    rig.player('idle')
    rig.advance(runtime.PERIOD)
    rig.advance(runtime.PERIOD)
    assert rig.services('set_screen') == [('bar_node_bar_set_screen', {'mode': 'off'})]
    rig.player('playing')
    rig.rt.entity_changed(PLAYER)
    assert rig.services('set_screen')[-1] == ('bar_node_bar_set_screen', {'mode': 'on'})
    assert len(rig.services('set_screen')) == 2


def test_wake_holds_on_then_reevaluates():
    rig = Rig()
    rig.player('idle')
    rig.event('hello')
    assert rig.services('set_screen')[-1][1] == {'mode': 'off'}
    rig.event('wake')
    assert rig.services('set_screen')[-1][1] == {'mode': 'on'}
    rig.advance(29)
    assert rig.services('set_screen')[-1][1] == {'mode': 'on'}
    rig.advance(2)
    assert rig.services('set_screen')[-1][1] == {'mode': 'off'}


def test_screen_off_event_stops_values_until_on():
    rig = Rig()
    rig.player('idle')
    rig.event('screen', 'off')
    rig.player('idle', media_title='A')
    rig.rt.entity_changed(PLAYER)
    assert rig.services('set_values') == []
    rig.event('screen', 'on')
    values = rig.services('set_values')
    assert len(values) == 1 and json.loads(values[0][1]['values'])['player']['title'] == 'A'


def test_listeners_drive_dim_then_off_after_hold():
    rig = Rig(WITH_LISTENERS)
    rig.player('idle')
    rig.entities[LISTENERS] = SimpleNamespace(state='1', attributes={'in_spot': True, 'people': [{'x': 1.0, 'y': 2.0}]})
    rig.rt.entity_changed(LISTENERS)
    assert rig.services('set_screen')[-1][1] == {'mode': 'dim'}
    rig.entities[LISTENERS] = SimpleNamespace(state='0', attributes={'in_spot': False})
    rig.rt.entity_changed(LISTENERS)
    rig.advance(119)
    assert rig.services('set_screen')[-1][1] == {'mode': 'dim'}
    rig.advance(2)
    assert rig.services('set_screen')[-1][1] == {'mode': 'off'}
    values = json.loads(rig.services('set_values')[-1][1]['values'])
    assert values['listeners'] == {'count': 0, 'in_spot': False, 'people': None}


def test_unavailable_listeners_start_absence_hold():
    rig = Rig(WITH_LISTENERS)
    rig.player('idle')
    rig.entities[LISTENERS] = SimpleNamespace(state='1', attributes={'in_spot': True})
    rig.rt.entity_changed(LISTENERS)
    rig.entities[LISTENERS] = SimpleNamespace(state='unavailable', attributes={})
    rig.rt.entity_changed(LISTENERS)
    assert rig.services('set_screen')[-1][1] == {'mode': 'dim'}
    rig.advance(121)
    assert rig.services('set_screen')[-1][1] == {'mode': 'off'}
    assert json.loads(rig.services('set_values')[-1][1]['values'])['listeners'] is None


def test_model_resent_when_projection_changes():
    rig = Rig()
    rig.player('idle')
    rig.advance(runtime.PERIOD)
    assert len(rig.services('set_model')) == 1
    rig.advance(runtime.PERIOD)
    assert len(rig.services('set_model')) == 1
    rig.provider_result = rig.room_payload('Other')
    rig.advance(runtime.PERIOD)
    models = rig.services('set_model')
    assert len(models) == 2 and json.loads(models[1][1]['model'])['system']['name'] == 'Other'


def test_provider_failure_gives_empty_model():
    rig = Rig()
    def boom(player):
        raise RuntimeError('x')
    rig.rt.provider = boom
    rig.event('hello')
    assert json.loads(dict(rig.services())['bar_node_bar_set_model']['model'])['system'] is None


def test_last_played_survives_stop_playing():
    rig = Rig()
    rig.player('playing', media_title='Song', media_artist='Art')
    rig.rt.entity_changed(PLAYER)
    rig.advance(1)
    rig.player('paused', media_title='Song', media_artist='Art')
    rig.event('hello')
    rig.player('idle')
    rig.event('hello')
    values = json.loads(rig.services('set_values')[-1][1]['values'])
    assert values['last_played']['title'] == 'Song'


def test_stop_cancels_timers_and_ignores_events():
    rig = Rig()
    rig.rt.stop()
    rig.advance(1000)
    rig.event('hello')
    rig.event('tap', 'play')
    assert rig.calls == []


def test_service_failure_does_not_raise():
    rig = Rig()
    def fail(*a):
        raise RuntimeError('no service')
    rig.rt.call_service = fail
    rig.event('hello')
    rig.event('tap', 'play')


def test_screen_off_then_wake_pushes_values():
    rig = Rig()
    rig.player('idle')
    rig.event('screen', 'off')
    rig.player('idle', media_title='Stale')
    rig.event('wake')
    assert rig.services('set_screen')[-1][1] == {'mode': 'on'}
    assert len(rig.services('set_values')) == 1
    rig.player('paused', media_title='Fresh')
    rig.rt.entity_changed(PLAYER)
    rig.advance(1)
    assert json.loads(rig.services('set_values')[-1][1]['values'])['player']['title'] == 'Fresh'


def test_screen_off_then_playing_pushes_values():
    rig = Rig()
    rig.player('idle')
    rig.event('screen', 'off')
    rig.player('playing', media_title='A')
    rig.rt.entity_changed(PLAYER)
    assert rig.services('set_screen')[-1][1] == {'mode': 'on'}
    values = rig.services('set_values')
    assert len(values) == 1 and json.loads(values[0][1]['values'])['player']['title'] == 'A'
    rig.player('playing', media_title='B')
    rig.rt.entity_changed(PLAYER)
    rig.advance(1)
    assert len(rig.services('set_values')) == 2


def test_volume_rejects_non_finite_values():
    rig = Rig()
    for value in (float('nan'), float('inf'), float('-inf')):
        rig.event('volume', None, value)
    assert rig.calls == []


def test_volume_accepts_the_bars_string_value():
    """ESPHome's homeassistant.event sends every data value as a string."""
    rig = Rig()
    rig.player('playing', volume_level=0.40)
    rig.event('volume', None, '42')
    assert rig.calls == [('media_player', 'volume_set', {'entity_id': PLAYER, 'volume_level': 0.42})]


def test_volume_ignores_non_numeric_strings():
    rig = Rig()
    for value in ('abc', 'nan', 'inf', '', None, True):
        rig.event('volume', None, value)
    assert rig.calls == []


def test_call_logged_contains_service_errors():
    class Services:
        async def async_call(self, domain, service, data, blocking=False):
            raise RuntimeError('ServiceNotFound')
    asyncio.run(runtime.call_logged(Services(), 'esphome', 'bar_node_bar_set_model', {}))
    asyncio.run(runtime.call_logged(Services(), 'media_player', 'media_play_pause', {}))


def test_call_logged_passes_the_call_through():
    seen = []
    class Services:
        async def async_call(self, domain, service, data, blocking=False):
            seen.append((domain, service, data, blocking))
    asyncio.run(runtime.call_logged(Services(), 'media_player', 'volume_set', {'a': 1}))
    # blocking, so a failure (a disconnected node) raises here and is logged at debug, not by HA as an error
    assert seen == [('media_player', 'volume_set', {'a': 1}, True)]


def test_config_accepts_a_reading_with_label_and_precision():
    bar = bar_config.validate({**BAR, 'readings': {'hegel-h400': [
        'sensor.hegel_listening_today', {'entity': 'sensor.hegel_mains_power', 'label': 'Pobór mocy', 'precision': 0}]}})
    assert bar['readings'] == {'hegel-h400': [
        'sensor.hegel_listening_today', {'entity': 'sensor.hegel_mains_power', 'label': 'Pobór mocy', 'precision': 0}]}
    assert {'sensor.hegel_listening_today', 'sensor.hegel_mains_power'} <= runtime.watched(bar)


def test_config_refuses_a_bad_reading_entry():
    import pytest
    for entry in ({'label': 'x'}, {'entity': 'sensor.a', 'extra': 1}, {'entity': 'sensor.a', 'precision': 7},
                  {'entity': 'sensor.a', 'precision': True}, {'entity': 'sensor.a', 'label': ''},
                  {'entity': 'sensor.a', 'label': 'x' * 41}):
        with pytest.raises(ValueError):
            bar_config.validate({**BAR, 'readings': {'amp': [entry]}})


def test_values_use_the_display_precision_the_runtime_is_given():
    calls = []
    entities = {'sensor.power': SimpleNamespace(state='94.36', attributes={'unit_of_measurement': 'W'})}
    rt = BarRuntime(bar_config.validate({**BAR, 'readings': {'amp': ['sensor.power']}}),
                    call_service=lambda d, s, data: calls.append(data), states=SimpleNamespace(get=entities.get),
                    later=lambda *a: None, clock=lambda: 0.0, provider=None, now=lambda: NOW,
                    precision=lambda e: 0 if e == 'sensor.power' else None)
    assert json.loads(rt.values())['readings']['amp'][0]['value'] == '94 W'


def test_registry_precision_prefers_the_user_setting_over_the_suggestion():
    assert runtime.registry_precision({'sensor': {'display_precision': 1, 'suggested_display_precision': 3}}) == 1
    assert runtime.registry_precision({'sensor': {'suggested_display_precision': 2}}) == 2
    assert runtime.registry_precision({'sensor': {'display_precision': None, 'suggested_display_precision': 0}}) == 0
    assert runtime.registry_precision({}) is None and runtime.registry_precision(None) is None
    assert runtime.registry_precision({'sensor': {'display_precision': 'x'}}) is None


def test_model_carries_hifisync_drawing_and_resends_when_its_revision_changes():
    rig = Rig()
    rig.player('idle')
    def payload(revision):
        p = rig.room_payload()
        p['snapshot']['system']['components'] = [{
            'id': 'amp', 'label': 'Amp', 'role': 'amplifier', 'quantity': 1,
            'drawingUrl': 'https://hifisync.com/api/component-drawing/v1/amp', 'drawingRevision': revision}]
        return p
    rig.provider_result = payload('0123456789abcdef')
    rig.advance(runtime.PERIOD)
    rig.provider_result = payload('fedcba9876543210')
    rig.advance(runtime.PERIOD)
    drawings = [json.loads(m[1]['model'])['system']['components'][0]['drawing'] for m in rig.services('set_model')]
    assert drawings == ['https://hifisync.com/api/component-drawing/v1/amp?r=0123456789abcdef',
                        'https://hifisync.com/api/component-drawing/v1/amp?r=fedcba9876543210']
