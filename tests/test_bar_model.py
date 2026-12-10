"""Bar model and values with fakes (no Home Assistant needed)."""
import importlib
import json
import logging
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

pkg = types.ModuleType('bar_model_package')
pkg.__path__ = [str(Path(__file__).parents[1] / 'custom_components/domosenso_frame')]
sys.modules[pkg.__name__] = pkg
bar_model = importlib.import_module('bar_model_package.bar_model')
bridge = importlib.import_module('bar_model_package.hifisync_bridge')

NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
RAW = json.loads((Path(__file__).parent / 'fixtures/bar/snapshot.json').read_text())
CONFIG = {'id': 'living', 'node': 'bar-node', 'player': 'media_player.living_room',
          'quality': 'sensor.living_quality', 'source': 'sensor.living_source',
          'details': ['sensor.living_rate', 'sensor.living_gone'],
          'readings': {'amp': ['sensor.amp_temp']}}


def projection():
    return bridge.sanitize(RAW, NOW)


def st(state, **attrs):
    return SimpleNamespace(state=state, attributes=attrs)


def states(**extra):
    base = {
        'media_player.living_room': st('playing', media_title='So What', media_artist='Miles Davis',
                                       media_album_name='Kind of Blue', app_name='Demo Music',
                                       volume_level=0.32, media_position=12, media_duration=545,
                                       entity_picture='/api/media_player_proxy/media_player.living_room?token=t'),
        'sensor.living_quality': st('24/96'), 'sensor.living_source': st('Streaming'),
        'sensor.living_rate': st('96', unit_of_measurement='kHz', friendly_name='Rate'),
        'sensor.living_gone': st('unavailable'),
        'sensor.amp_temp': st('41.5', unit_of_measurement='°C', friendly_name='Amp temperature'),
    }
    return {**base, **extra}


def test_model_orders_system_like_ramka():
    model = bar_model.build_model(CONFIG, projection(), 'en', None)
    comps = model['system']['components']
    assert [c['key'] for c in comps] == ['streamer:0', 'amp:0', 'sub:0', 'speakers:0', 'speakers:1']
    assert [(c['id'], c['index']) for c in comps[3:]] == [('speakers', 0), ('speakers', 1)]
    assert model['system']['name'] == 'Demo Hi-Fi'
    assert model['system']['components'][0] == {'key': 'streamer:0', 'id': 'streamer', 'index': 0, 'label': 'Network Streamer', 'role': 'source', 'image': None, 'drawing': None}
    assert model['v'] == 1 and model['class'] == 'bar-1920x480' and model['lang'] == 'en'
    assert model['strings']['last_played'] == 'Last played'


def test_model_without_snapshot_has_no_system_or_room():
    model = bar_model.build_model(CONFIG, None, 'pl', None)
    assert model['system'] is None and model['room'] is None
    assert model['strings']['last_played'] == 'Ostatnio grane'


def test_room_keeps_placements_in_metres():
    room = bar_model.build_model(CONFIG, projection(), 'de', None)['room']
    assert room['widthM'] == 4.6 and room['lengthM'] == 6.2 and room['image'] is None
    assert [(p['role'], p['xM'], p['yM']) for p in room['placements']] == [
        ('left', 1.2, 0.5), ('right', 3.4, 0.5), ('subwoofer', 0.4, 0.3), ('listening', 2.3, 5.3)]


def test_values_from_demo_player_playing():
    v = bar_model.build_values(CONFIG, states(), {'count': 1, 'in_spot': True, 'people': None}, None)
    p = v['player']
    assert (p['state'], p['title'], p['artist'], p['album'], p['service']) == (
        'playing', 'So What', 'Miles Davis', 'Kind of Blue', 'Demo Music')
    assert p['volume'] == 32 and p['position'] == 12 and p['duration'] == 545
    assert p['cover'] == '/api/media_player_proxy/media_player.living_room?token=t'
    assert p['quality'] == '24/96' and p['source'] == 'Streaming'
    assert p['details'] == [{'label': 'Rate', 'value': '96 kHz', 'state': 'ok'}]
    assert v['readings'] == {'amp': [{'label': 'Amp temperature', 'value': '41.5 °C', 'state': 'ok'}]}
    assert v['listeners']['count'] == 1


def test_values_radio_without_duration_or_cover():
    radio = st('playing', media_title='Jazz FM', app_name='Radio', volume_level=0.5, entity_picture=None)
    p = bar_model.build_values(CONFIG, states(**{'media_player.living_room': radio}), None, None)['player']
    assert p['duration'] is None and p['position'] is None and p['cover'] is None
    assert p['artist'] is None and p['volume'] == 50


def test_last_played_kept_when_paused():
    playing = bar_model.build_values(CONFIG, states(), None, None)
    memory = bar_model.update_last_played(None, playing['player'])
    assert memory == {'title': 'So What', 'artist': 'Miles Davis', 'album': 'Kind of Blue',
                      'cover': '/api/media_player_proxy/media_player.living_room?token=t'}
    paused = states(**{'media_player.living_room': st('paused', media_title='Other', volume_level=0.1)})
    values = bar_model.build_values(CONFIG, paused, None, memory)
    assert values['last_played'] == memory
    assert bar_model.update_last_played(memory, values['player']) == memory


def test_model_over_limit_is_cut_and_logged(caplog):
    raw = json.loads(json.dumps(RAW))
    comps = [{'id': f'c{i}', 'label': 'L' * 120, 'role': 'amplifier', 'quantity': 1} for i in range(60)]
    raw['snapshot']['system'] = {'id': 's', 'name': 'Big', 'components': comps, 'rack': []}
    huge = bridge.sanitize(raw, NOW)
    big = lambda cid: 'https://example.invalid/' + 'x' * 700 + cid
    with caplog.at_level(logging.WARNING):
        model = bar_model.build_model(CONFIG, huge, 'en', big)
    assert bar_model.fits(bar_model.encode(model))
    parts = model['system']['components']
    assert 0 < len(parts) < 60 and all(p['label'] is None for p in parts)
    assert parts[0]['key'] == 'c0:0'
    assert sum('exceeds' in r.message for r in caplog.records) == 1


def test_small_model_is_untouched_and_labels_kept(caplog):
    model = bar_model.build_model(CONFIG, projection(), 'en', None)
    assert all(c['label'] for c in model['system']['components']) and not caplog.records
    assert bar_model.encode({'a': 'ż'}) == '{"a":"ż"}' and bar_model.fits('x' * 32768) and not bar_model.fits('x' * 32769)


def _big_projection(components=0, placements=0, quantity=1):
    comps = [{'id': f'c{i}', 'label': 'L' * 200, 'role': 'amplifier', 'quantity': quantity} for i in range(components)]
    room = {'name': 'R', 'widthM': 4.0, 'lengthM': 5.0, 'heightM': None,
            'placements': [{'role': 'listening', 'xM': 1.123456789, 'yM': 2.123456789, 'rotationDeg': None}] * placements}
    return {'snapshot': {'version': 1, 'revision': 'r', 'system': {'id': 's', 'name': 'S', 'components': comps, 'rack': []},
                         'room': room}, 'stale': False, 'validUntil': 'x'}


def test_cut_stops_after_labels_when_enough(caplog):
    # 256 parts with long labels do not fit; blanking labels alone does.
    with caplog.at_level(logging.WARNING):
        model = bar_model.build_model(CONFIG, _big_projection(components=64, quantity=4), 'en', None)
    parts = model['system']['components']
    assert bar_model.fits(bar_model.encode(model)) and len(parts) == 256 and all(p['label'] is None for p in parts)
    assert model['room'] is not None
    messages = [r.message for r in caplog.records]
    assert len(messages) == 1 and 'component labels' in messages[0] and 'components' not in messages[0].replace('component labels', '')


def test_cut_drops_room_when_it_alone_is_too_large(caplog):
    with caplog.at_level(logging.WARNING):
        model = bar_model.build_model(CONFIG, _big_projection(components=0, placements=1000), 'en', None)
    assert bar_model.fits(bar_model.encode(model)) and model['room'] is None
    assert model['system']['components'] == []
    assert len(caplog.records) == 1 and 'room' in caplog.records[0].message


FIRMWARE_KEYS = {
    'last_played', 'system', 'room', 'listeners', 'unavailable', 'paused', 'idle', 'playing', 'offline',
    'overview_system', 'plan', 'of', 'listeners_count', 'in_spot', 'from_spot', 'sub',
    'listener', 'front_wall', 'side_wall', 'angle', 'player', 'readings', 'input', 'signal', 'quality', 'volume',
    *('role_' + r for r in ('speaker', 'speakers', 'speaker_pair', 'subwoofer', 'subwoofers', 'subwoofer_pair',
                            'amplifier', 'source', 'dac', 'processor', 'headphone_amp', 'headphones', 'other')),
}


def test_strings_cover_every_key_the_firmware_reads_in_every_language():
    strings = importlib.import_module('bar_model_package.bar_strings')
    for lang, table in strings.STRINGS.items():
        assert set(table) == FIRMWARE_KEYS, lang
        assert all(isinstance(v, str) and v for v in table.values()), lang
        assert '{count}' in table['listeners_count'], lang


def test_right_half_strings_follow_the_ramka():
    model = bar_model.build_model(CONFIG, projection(), 'pl', None)
    s = model['strings']
    assert (s['role_speaker_pair'], s['plan'], s['of'], s['listeners_count']) == (
        'Para kolumn', 'Rzut z góry', 'z', 'Na kanapie: {count}')
    assert bar_model.build_model(CONFIG, projection(), 'de', None)['strings']['front_wall'] == 'Zur Vorderwand'


def test_reading_rounds_a_long_number_to_two_decimals():
    s = {'sensor.listening': st('6.17759272449546', unit_of_measurement='h', friendly_name='Listening today')}
    assert bar_model.build_values({**CONFIG, 'readings': {'amp': ['sensor.listening']}}, {**states(), **s}, None, None)[
        'readings']['amp'][0]['value'] == '6.18 h'


def test_reading_keeps_whole_numbers_and_text():
    s = {'sensor.tracks': st('117'), 'sensor.codec': st('FLAC'), 'sensor.power': st('94.30', unit_of_measurement='W')}
    cfg = {**CONFIG, 'readings': {'amp': ['sensor.tracks', 'sensor.codec', 'sensor.power']}}
    values = [r['value'] for r in bar_model.build_values(cfg, {**states(), **s}, None, None)['readings']['amp']]
    assert values == ['117', 'FLAC', '94.3 W']


def test_reading_uses_the_entity_display_precision():
    s = {'sensor.listening': st('6.17759272449546', unit_of_measurement='h')}
    cfg = {**CONFIG, 'readings': {'amp': ['sensor.listening']}}
    v = bar_model.build_values(cfg, {**states(), **s}, None, None, precision=lambda e: 1 if e == 'sensor.listening' else None)
    assert v['readings']['amp'][0]['value'] == '6.2 h'


def test_reading_label_and_precision_from_the_bar_config_win():
    s = {'sensor.power': st('94.36', unit_of_measurement='W', friendly_name='Hegel zasilanie Power')}
    cfg = {**CONFIG, 'readings': {'amp': [{'entity': 'sensor.power', 'label': 'Pobór mocy', 'precision': 0}]}}
    v = bar_model.build_values(cfg, {**states(), **s}, None, None, precision=lambda e: 2)
    assert v['readings']['amp'] == [{'label': 'Pobór mocy', 'value': '94 W', 'state': 'ok'}]


def test_unavailable_reading_keeps_its_configured_label():
    cfg = {**CONFIG, 'readings': {'amp': [{'entity': 'sensor.gone', 'label': 'Pobór mocy'}]}}
    v = bar_model.build_values(cfg, states(), None, None)
    assert v['readings']['amp'] == [{'label': 'Pobór mocy', 'value': None, 'state': 'unavailable'}]


DRAWING_URL = 'https://hifisync.com/api/component-drawing/v1/amp'
REVISION = '0123456789abcdef'


def _with_drawing(url=DRAWING_URL, revision=REVISION, cid='amp'):
    raw = json.loads(json.dumps(RAW))
    for c in raw['snapshot']['system']['components']:
        if c['id'] == cid:
            c['drawingUrl'], c['drawingRevision'] = url, revision
    return raw


def test_bar_drawing_is_the_hifisync_url_with_its_revision():
    projection = bridge.sanitize(_with_drawing(), NOW, drawing_urls=True)
    model = bar_model.build_model(CONFIG, projection, 'en', None)
    by_id = {c['id']: c for c in model['system']['components']}
    assert by_id['amp']['drawing'] == DRAWING_URL + '?r=' + REVISION
    assert by_id['streamer']['drawing'] is None and by_id['speakers']['drawing'] is None


def test_drawing_urls_pass_only_when_asked():
    plain = bridge.sanitize(_with_drawing(), NOW)
    assert all('drawingUrl' not in c for c in plain['snapshot']['system']['components'])


def test_drawing_url_is_dropped_when_unsafe_or_not_this_element():
    bad = [
        ('http://hifisync.com/api/component-drawing/v1/amp', REVISION),  # not HTTPS
        ('https://hifisync.com/api/component-drawing/v1/sub', REVISION),  # another element
        ('https://hifisync.com/api/component-drawing/v1/amp ', REVISION),  # whitespace
        ('https://hifisync.com/api/component-drawing/v1/amp?x=1', REVISION),
        ('https://' + 'h' * 500 + '.com/api/component-drawing/v1/amp', REVISION),  # too long
        (DRAWING_URL, '0123456789ABCDEF'),
        (DRAWING_URL, '0123'),
        (DRAWING_URL, None),
        (None, REVISION),
        (42, REVISION),
    ]
    for url, revision in bad:
        projection = bridge.sanitize(_with_drawing(url, revision), NOW, drawing_urls=True)
        assert projection is not None, (url, revision)
        amp = next(c for c in projection['snapshot']['system']['components'] if c['id'] == 'amp')
        assert 'drawingUrl' not in amp and 'drawingRevision' not in amp, (url, revision)


def test_preview_origin_drawing_passes():
    url = 'https://hifisync-abc1234-team.vercel.app/api/component-drawing/v1/amp'
    projection = bridge.sanitize(_with_drawing(url), NOW, drawing_urls=True)
    amp = next(c for c in projection['snapshot']['system']['components'] if c['id'] == 'amp')
    assert amp['drawingUrl'] == url and amp['drawingRevision'] == REVISION


def test_cut_drops_drawings_after_labels(caplog):
    raw = _big_projection(components=64, quantity=4)
    for c in raw['snapshot']['system']['components']:
        c['drawingUrl'] = 'https://hifisync.com/api/component-drawing/v1/' + c['id']
        c['drawingRevision'] = REVISION
    with caplog.at_level(logging.WARNING):
        model = bar_model.build_model(CONFIG, raw, 'en', None)
    parts = model['system']['components']
    assert bar_model.fits(bar_model.encode(model)) and len(parts) == 256
    assert all(p['label'] is None and p['drawing'] is None for p in parts)
    assert 'component drawings' in caplog.records[0].message
