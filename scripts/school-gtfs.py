"""Extract dated direct trips between two public stops from an official static GTFS ZIP."""

import argparse
import csv
from datetime import date, timedelta
from collections import defaultdict
import io
import json
from zipfile import ZipFile


def records(feed, name):
    if name in feed.namelist():
        with feed.open(name) as source:
            yield from csv.DictReader(io.TextIOWrapper(source, encoding='utf-8-sig'))


def dates(text):
    return date.fromisoformat(text)


def trips_for_path(filename, operator, line, home, school, first, last):
    with ZipFile(filename) as feed:
        agency = {x['agency_id'] for x in records(feed, 'agency.txt') if operator.casefold() in x['agency_name'].casefold()}
        routes = {x['route_id'] for x in records(feed, 'routes.txt')
                  if x.get('agency_id') in agency and x['route_short_name'] == line and x['route_type'] in ('3', '700')}
        trips = {x['trip_id']: x['service_id'] for x in records(feed, 'trips.txt') if x['route_id'] in routes}
        stops = {x['stop_id']: x['stop_name'] for x in records(feed, 'stops.txt') if x['stop_name'] in (home, school)}
        assert set(stops.values()) == {home, school}, 'Both exact public stop names are required'
        assert trips, 'Operator and route were not found'
        days = defaultdict(set)
        wanted = set(trips.values())
        for entry in records(feed, 'calendar.txt'):
            if entry['service_id'] not in wanted:
                continue
            current = max(dates(entry['start_date']), first)
            stop = min(dates(entry['end_date']), last)
            weekdays = [entry[name] == '1' for name in
                        ('monday','tuesday','wednesday','thursday','friday','saturday','sunday')]
            while current <= stop:
                if weekdays[current.weekday()]:
                    days[entry['service_id']].add(current)
                current += timedelta(days=1)
        for entry in records(feed, 'calendar_dates.txt'):
            if entry['service_id'] not in wanted:
                continue
            day = dates(entry['date'])
            if not first <= day <= last:
                continue
            change = days[entry['service_id']]
            if entry['exception_type'] == '1':
                change.add(day)
            elif entry['exception_type'] == '2':
                change.discard(day)
        rows = defaultdict(list)
        for entry in records(feed, 'stop_times.txt'):
            if entry['trip_id'] in trips and entry['stop_id'] in stops:
                rows[entry['trip_id']].append(entry)

    result = defaultdict(lambda: {'outbound': set(), 'return': set()})
    for trip, matches in rows.items():
        if len(matches) != 2:
            continue
        origin, target = sorted(matches, key=lambda row: int(row['stop_sequence']))
        if stops[origin['stop_id']] == stops[target['stop_id']] or origin.get('pickup_type') == '1' or target.get('drop_off_type') == '1':
            continue
        def minutes(value):
            hh, mm, ss = map(int, value.split(':'))
            return hh * 60 + mm + (ss > 0)
        pair = (minutes(origin['departure_time']), minutes(target['arrival_time']))
        if not 0 <= pair[0] < pair[1] < 1440:
            continue
        direction = 'outbound' if stops[origin['stop_id']] == home else 'return'
        for day in days[trips[trip]]:
            result[day.isoformat()][direction].add(pair)
    return {day: {direction: sorted(items) for direction, items in paths.items()}
            for day, paths in sorted(result.items())}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('zip', nargs='+')
    parser.add_argument('--operator', required=True)
    parser.add_argument('--line', required=True)
    parser.add_argument('--home', required=True)
    parser.add_argument('--school', required=True)
    parser.add_argument('--first', type=dates, required=True)
    parser.add_argument('--last', type=dates, required=True)
    args = parser.parse_args()
    result = {}
    for filename in args.zip:
        result.update(trips_for_path(filename, args.operator, args.line, args.home,
                                     args.school, args.first, args.last))
    assert result, 'No dated direct journeys'
    print(json.dumps(result, separators=(',', ':')))
