"""Relate nearby probes to measured opening episodes on the local floor plan."""

from bisect import bisect_right
from datetime import timedelta
from math import dist, isfinite
from statistics import median

WINDOW_HISTORY = timedelta(days=14)
WINDOW_PERIOD = timedelta(minutes=20)
PROBE_AGE = timedelta(minutes=10)
OUTDOOR_AGE = timedelta(minutes=90)
MIN_PAIRS = 3


def pair(x, y):
    if all(type(value) in (int, float) and isfinite(value) for value in (x, y)):
        return x, y
    return None


def nearest(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = dx * dx + dy * dy
    along = max(0, min(1, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length)) if length else 0
    return start[0] + along * dx, start[1] + along * dy


def inside(point, edges):
    x, y = point
    intersections = sum(
        x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
        for a, b in edges if (a[1] > y) != (b[1] > y)
    )
    return bool(intersections % 2) or any(dist(point, nearest(point, a, b)) < .01 for a, b in edges)


def nearby(dashboard, contact, radius):
    """Find explicitly placed pots inside the room, measuring to the opening segment."""
    try:
        floors = [floor for view in dashboard['views'] for card in view.get('cards', [])
                  if card.get('type') == 'custom:floorplan-card' for floor in card['plan']['floors']]
        matches = [(floor, opening) for floor in floors for opening in floor.get('openings', [])
                   if opening.get('entity') == contact and opening.get('kind') == 'window']
        if len(matches) != 1:
            return {}
        floor, opening = matches[0]
        area, other = opening['rooms']
        if area is None:
            area, other = other, area
        if area is None or other is not None:
            return {}
        [polygon] = [room['polygon'] for room in floor['rooms'] if room['area_id'] == area]
        vertices = [pair(*vertex) for vertex in polygon]
        center = pair(*opening['at'])
        width = opening.get('width', 1)
        if not center or len(vertices) < 3 or not all(vertices) or not pair(width, 0) or width <= 0:
            return {}
        edges = list(zip(vertices, vertices[1:] + vertices[:1]))
        a, b = min(edges, key=lambda edge: dist(center, nearest(center, *edge)))
        projected = nearest(center, a, b)
        length = dist(a, b)
        if length < width or dist(center, projected) > .15:
            return {}
        x, y = (width / (2 * length) * (v - u) for u, v in zip(a, b))
        sash = (nearest((projected[0] - x, projected[1] - y), a, b),
                nearest((projected[0] + x, projected[1] + y), a, b))
        result = {}
        for point in floor['points']:
            entity = point.get('entity_id')
            spot = pair(point.get('x'), point.get('y'))
            if not isinstance(entity, str) or not entity.startswith('plant.') or point.get('placed') is not True or not spot:
                continue
            distance = dist(spot, nearest(spot, *sash))
            if distance <= radius and inside(spot, edges):
                result[entity] = round(distance, 1)
        return result
    except (AttributeError, KeyError, TypeError, ValueError):
        return {}


def lookup(rows, max_age):
    times = [t for t, _ in rows]
    def at(when):
        index = bisect_right(times, when) - 1
        if index >= 0 and when - times[index] <= max_age and rows[index][1] is not None:
            return rows[index]
        return None
    return at


def unchanged(contacts, times, start, end, state):
    index = bisect_right(times, start) - 1
    return index >= 0 and contacts[index][1] == state and all(
        value == state for _, value in contacts[index+1:bisect_right(times, end)]
    )


def outdoor_contrast(pairs):
    if len(pairs) < MIN_PAIRS * 2:
        return None
    split = median(outdoor for outdoor, _, _ in pairs)
    cool = [(outdoor, difference) for outdoor, difference, _ in pairs if outdoor < split]
    mild = [(outdoor, difference) for outdoor, difference, _ in pairs if outdoor >= split]
    if min(len(cool), len(mild)) < MIN_PAIRS or median(x for x, _ in mild) - median(x for x, _ in cool) < 3:
        return None
    return {'belowC': round(split, 1), 'coolDeltaC': round(median(y for _, y in cool), 1),
            'mildDeltaC': round(median(y for _, y in mild), 1),
            'coolPairs': len(cool), 'mildPairs': len(mild)}


def compare(contacts, outdoors, pots, end, zone, cold_limit):
    """Match 20-minute changes by local clock, outside temperature and pot baseline."""
    # The recorder may send an unchanged state again. Only actual transitions delimit periods.
    changes = []
    for t, value in contacts:
        if not changes or changes[-1][1] != value:
            changes.append((t, value))
    times = [t for t, _ in changes]
    outside_at, pot_at = lookup(outdoors, OUTDOOR_AGE), lookup(pots, PROBE_AGE)
    start = end - WINDOW_HISTORY

    def reading(at):
        outside = outside_at(at)
        before, after = pot_at(at), pot_at(at + WINDOW_PERIOD)
        if outside and before and after and after[0] > at:
            return outside[1], before[1], after[1]
        return None

    pairs, used = [], []
    episodes = 0
    for index, (at, state) in enumerate(changes[1:], 1):
        previous, old_state = changes[index - 1]
        if (state != 'on' or old_state != 'off' or previous > at - WINDOW_PERIOD
                or at + WINDOW_PERIOD > end or at < start
                or not unchanged(changes, times, at, at + WINDOW_PERIOD, 'on')):
            continue
        opened = reading(at)
        if not opened:
            continue
        episodes += 1
        outdoor, before, after = opened
        local = at.astimezone(zone)
        controls = []
        for day in range(-WINDOW_HISTORY.days, WINDOW_HISTORY.days + 1):
            if not day:
                continue
            candidate = (local + timedelta(days=day)).astimezone(at.tzinfo)
            if (candidate - WINDOW_PERIOD < start or candidate + WINDOW_PERIOD > end
                    or any(abs(candidate - used_at) <= WINDOW_PERIOD * 2 for used_at in used)
                    or not unchanged(changes, times, candidate - WINDOW_PERIOD, candidate + WINDOW_PERIOD, 'off')):
                continue
            closed = reading(candidate)
            if closed and abs(closed[0] - outdoor) <= 2 and abs(closed[1] - before) <= 2:
                controls.append((abs(closed[0] - outdoor) + abs(closed[1] - before), abs(day), candidate, closed))
        if controls:
            _, _, candidate, (_, closed_before, closed_after) = min(controls)
            used.append(candidate)
            pairs.append((outdoor, (after - before) - (closed_after - closed_before), after))

    count = len(pairs)
    differences = [difference for _, difference, _ in pairs]
    more_cooling = count >= MIN_PAIRS and median(differences) <= -1 and sum(d <= -.75 for d in differences) * 3 >= count * 2
    return {'episodes': episodes, 'pairs': count,
            'deltaC': round(median(differences), 1) if count >= MIN_PAIRS else None,
            'outsideMinC': round(min(x for x, _, _ in pairs), 1) if count else None,
            'outsideMaxC': round(max(x for x, _, _ in pairs), 1) if count else None,
            'actionable': more_cooling and any(after <= cold_limit for _, _, after in pairs),
            'contrast': outdoor_contrast(pairs)}


def summaries(inventory, locations, series, settings, now, zone):
    return {
        entity: {'label': settings['label'], 'distanceM': distance, **compare(
            series.get(settings['window'], []), series.get(settings['outside_temperature'], []),
            series.get(inventory[entity]['sensors'][1], []), now, zone, inventory[entity]['coldLimit'])}
        for entity, distance in locations.items()
    }
