"""Check which measured options may be sent to the local model."""

from importlib import import_module

from test_timer_api import api_rig


def test_light_options_require_matching_days_and_an_adequate_temperature():
    api_rig()
    audit = import_module('timer_package.home_status_plant_audit')
    subject = {'name': 'Example plant', 'room': 'Kitchen', 'species': 'Example species',
               'care': 'bright filtered light', 'coldLimit': 15, 'lux': 100, 'minC': 19,
               'soil': 30, 'soilLow': False, 'lightLow': True, 'coldNights': 0}
    data = {**subject, 'nights': 7}
    points = [('cold', {**data, 'minC': 13}, [(100, 400)] * 7),
              ('dark', {**data, 'minC': 20}, [(100, 110)] * 7),
              ('bright', {**data, 'name': 'Known plant', 'minC': 17}, [(100, 220)] * 6)]
    choices = audit.recommendation_options(subject, points)
    assert [row['code'] for row in choices] == ['light_1', 'inspect', 'keep']
    assert choices[0]['site']['lux'] == 220
    assert choices[0]['site']['currentLux'] == 100
    assert choices[0]['site']['days'] == 6


def test_map_joins_legacy_audit_to_explicit_allowed_positions_and_local_images():
    api_rig()
    project = import_module('timer_package.home_status_plant_map').project
    rows = [{'name': 'Fern', 'room': 'Office', 'site': {'name': 'Palm', 'room': 'Hall'}}]
    plants = {
        'plant.fern': {'name': 'Fern', 'room': 'Office', 'photo': '/local/plants/fern.jpg'},
        'plant.palm': {'name': 'Palm', 'room': 'Hall', 'photo': 'https://example.com/palm.jpg'},
    }
    floor = {'floor_id': 'main', 'rooms': [
        {'area_id': 'office', 'polygon': [[0, 0], [8, 0], [8, 8], [0, 8]]}], 'points': [
        {'entity_id': 'plant.fern', 'x': 3, 'y': 4, 'placed': True},
        {'entity_id': 'plant.palm', 'x': 6, 'y': 2, 'placed': True},
        {'entity_id': 'plant.unknown', 'x': 2, 'y': 4, 'placed': True},
    ]}
    dashboard = {'views': [{'cards': [{'type': 'custom:floorplan-card', 'plan': {'floors': [floor]}}]}]}
    result = project({'rows': rows}, dashboard, plants, lambda _: 'Office')
    marker = result['rows'][0]['marker']
    assert marker['point'] == {'floor': 'main', 'x': 3, 'y': 4}
    assert marker['destination'] == {'floor': 'main', 'x': 6, 'y': 2}
    assert marker['photo'] == '/local/plants/fern.jpg'
    assert result['floors'][0]['rooms'][0]['name'] == 'Office'
    assert 'plant.unknown' not in str(result)
    assert 'https://' not in str(result)
    assert 'marker' not in rows[0]

    # An ambiguous legacy name and an unplaced alternative must not invent positions.
    floor['points'][1]['placed'] = False
    plants['plant.duplicate'] = plants['plant.fern']
    marker = project({'rows': rows}, dashboard, plants, lambda _: 'Office')['rows'][0]['marker']
    assert marker['point'] is marker['destination'] is marker['photo'] is None
