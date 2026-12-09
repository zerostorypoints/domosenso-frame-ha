"""Project a local Floorplan into a read-only plant-audit snapshot."""

from collections import Counter
from hashlib import sha256
from math import isfinite
import re

PHOTO = re.compile(r'/local/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.(?:jpe?g|png|webp)', re.ASCII | re.I)
FLOOR_ID = re.compile(r'[a-zA-Z0-9_-]{1,72}')


def coordinate(value):
    return type(value) in (int, float) and isfinite(value) and abs(value) <= 1000


def vertex(value):
    return isinstance(value, (list, tuple)) and len(value) == 2 and all(map(coordinate, value))


def local_photo(path):
    return path if isinstance(path, str) and len(path) <= 250 and PHOTO.fullmatch(path) else None


def floorplans(dashboard):
    cards = (card for view in (dashboard or {}).get('views', []) for card in view.get('cards', []))
    return [floor for card in cards if card.get('type') == 'custom:floorplan-card'
            for floor in card.get('plan', {}).get('floors', [])]


def geometry(dashboard, plants, area_name, contact):
    floors, placements = {}, {}
    seen = set()
    try:
        plans = floorplans(dashboard)
        counts = Counter(floor.get('floor_id') for floor in plans)
        for floor in plans:
            floor_id = floor.get('floor_id')
            if not isinstance(floor_id, str) or not FLOOR_ID.fullmatch(floor_id) or counts[floor_id] != 1:
                continue
            rooms = []
            for room in floor.get('rooms', [])[:40]:
                polygon = room.get('polygon')
                if isinstance(polygon, list) and 3 <= len(polygon) <= 32 and all(map(vertex, polygon)):
                    name = area_name(room.get('area_id'))
                    rooms.append({'name': name, 'polygon': polygon})
            if not rooms or len(floors) == 4:
                continue
            window = None
            matches = [opening for opening in floor.get('openings', [])
                       if contact and opening.get('entity') == contact and opening.get('kind') == 'window']
            if len(matches) == 1 and vertex(matches[0].get('at')):
                window = matches[0]['at']
            floors[floor_id] = {'id': floor_id, 'rooms': rooms, 'window': window}
            for point in floor.get('points', []):
                entity = point.get('entity_id')
                x, y = point.get('x'), point.get('y')
                if entity not in plants or point.get('placed') is not True or not vertex((x, y)):
                    continue
                if entity in seen:
                    placements.pop(entity, None)
                else:
                    placements[entity] = {'floor': floor_id, 'x': x, 'y': y}
                    seen.add(entity)
    except (AttributeError, TypeError):
        return {}, {}
    return floors, placements


def project(snapshot, dashboard, plants, area_name, contact=None):
    floors, placements = geometry(dashboard, plants, area_name, contact)
    names = {}
    for entity, plant in plants.items():
        names.setdefault((plant['name'], plant['room']), []).append(entity)

    def resolve(item, recorded):
        if not item:
            return None
        if recorded:
            return recorded if recorded in plants else None
        entities = names.get((item['name'], item['room']), [])
        return entities[0] if len(entities) == 1 else None

    result = []
    used_floors = set()
    for index, row in enumerate(snapshot['rows']):
        entity = resolve(row, row.get('_plant'))
        site = resolve(row['site'], row.get('_site'))
        identity = entity or repr((index, row['name'], row['room']))
        marker = {
            'key': sha256(identity.encode()).hexdigest()[:12],
            'photo': local_photo(plants.get(entity, {}).get('photo')),
            'point': placements.get(entity),
            'destination': placements.get(site),
        }
        used_floors.update(p['floor'] for p in (marker['point'], marker['destination']) if p)
        result.append({**{k: v for k, v in row.items() if not k.startswith('_')}, 'marker': marker})
    return {**snapshot, 'rows': result, 'floors': [floor for key, floor in floors.items() if key in used_floors]}
