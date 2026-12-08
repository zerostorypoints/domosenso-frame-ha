"""Read tools and verified departure reminders for one paired Frame endpoint."""

from dataclasses import dataclass, field
from datetime import timedelta
from uuid import uuid4

from .co2_shadow import event_title, timed_event
from .school_commute import bus_pair, clothing_options, commute_policy, trip_weather

TOOLS = ('school_calendar', 'school_commute', 'school_weather')
CHOICES = ('regular', 'extra_time', 'check_route')
WET = frozenset(('rainy', 'pouring', 'snowy-rainy'))
HAZARDOUS = frozenset(('hail', 'lightning', 'lightning-rainy', 'snowy', 'exceptional'))
LEAD = timedelta(minutes=5)
GRACE = timedelta(minutes=5)
ASSESSMENT_WINDOW = timedelta(minutes=25)
WEATHER_BUFFER = timedelta(minutes=5)
BUS_LEAD = timedelta(minutes=15)
LOCAL_PRESENCE_AGE = timedelta(seconds=35)
UPSTREAM_PRESENCE_AGE = timedelta(seconds=90)


def confirmed_away(state, now):
    if not state or state.state != 'on' or state.attributes.get('restored'):
        return False
    upstream = timed_event(state.attributes.get('observed_at'))
    reported = getattr(state, 'last_reported', None)
    return (upstream is not None and reported is not None
            and timedelta() <= now - upstream <= UPSTREAM_PRESENCE_AGE
            and timedelta() <= now - reported <= LOCAL_PRESENCE_AGE)



@dataclass(frozen=True)
class Departure:
    starts: object
    ends: object
    key: str
    label: str
    mode: str
    minutes: int

    @property
    def regular_at(self):
        return self.starts - timedelta(minutes=self.minutes)

    def departure_at(self, choice):
        buffer = WEATHER_BUFFER if choice != 'regular' else timedelta()
        return self.regular_at - buffer


@dataclass
class Job:
    departure: Departure
    version: int
    id: str = field(default_factory=lambda: uuid4().hex)
    reads: dict = field(default_factory=dict)


def weather_options(weather):
    condition = weather.get('condition') if weather else None
    temperature = weather.get('temperatureC') if weather else None
    if condition in HAZARDOUS or (condition in WET and temperature is not None and temperature <= 0):
        return ('check_route',)
    if condition in WET:
        return ('regular', 'extra_time', 'check_route')
    return ('regular',)


def supports_decision(options, decision, version):
    if version == 1:
        return decision in options
    choice, clothing = decision
    clothes = options[2].get(choice)
    return clothes is not None and clothing in (clothes or (None,))


class SchoolDepartures:
    def __init__(self, routes, timezone=None):
        self.routes = {event_title(title): route for title, route in routes.items()}
        self.timezone = timezone
        self.hours = ()
        self.forecast_until = None
        self.schedule = ()
        self.fresh_until = None
        self.jobs = {}
        self.results = {}

    def observe(self, events, until):
        departures = {}
        for event in events:
            if not isinstance(event, dict):
                continue
            key = event_title(event.get('summary'))
            route = self.routes.get(key)
            if not route:
                continue
            starts, ends = (timed_event(event.get(key)) for key in ('start', 'end'))
            if starts and ends and starts < ends:
                previous = departures.get((starts,key))
                if previous is None or previous.ends < ends:
                    departures[(starts,key)] = Departure(starts, ends, key, route['label'], route['mode'], route['minutes'])
        self.schedule = tuple(sorted(departures.values(), key=lambda row: (row.regular_at, row.label, row.mode)))
        self.fresh_until = until

    def plan(self, row, now, read_forecast=True):
        route = self.routes[row.key]
        ride = bus_pair(route['bus'], row.starts, row.ends, self.timezone) if route.get('bus') else None
        walk = route.get('rain_walk_minutes') or row.minutes
        from_home = min(row.regular_at, row.starts - timedelta(minutes=walk), ride['leaveAt'] if ride else row.starts)
        back_home = max(row.ends + timedelta(minutes=max(walk,row.minutes)), ride['homeAt'] if ride else row.ends)
        hours = self.hours if read_forecast and self.forecast_until and now < self.forecast_until else ()
        forecast = {'outbound':trip_weather(hours, from_home, row.starts), 'return':trip_weather(hours, row.ends, back_home)}
        choices = commute_policy(route.get('heavy_rain'), route.get('bus'), route.get('rain_walk_minutes'),
                                 forecast, row.starts, row.ends, self.timezone)
        clothes = {choice:clothing_options(row.mode, choice, forecast) for choice in choices}
        return forecast, choices, clothes

    def eligible(self, now, version=1):

        if self.fresh_until is None or now >= self.fresh_until:
            return ()
        horizon = timedelta(minutes=105) if version == 2 else ASSESSMENT_WINDOW
        return tuple(row for row in self.schedule
                     if row.regular_at - horizon <= now <= row.regular_at + GRACE and now < row.starts)

    def result(self, row, binding, options, version):
        saved = self.results.get((binding.device, row))
        if saved and saved[:2] == (binding, version) and supports_decision(options, saved[2], version):
            return saved[2]
        return None

    def forget(self, scope):
        self.jobs.pop(scope, None)

    def dispatch(self, action, msg, scope, binding, now, read_weather, read_forecast=True):
        version = msg.get('version', 1)
        rows = self.eligible(now, version)
        def evidence(row):
            return self.plan(row, now, read_forecast) if version == 2 else weather_options(read_weather())
        if action == 'school_job':
            self.results = {key: value for key, value in self.results.items()
                            if now <= key[1].regular_at + GRACE}
            row = next((row for row in rows if self.result(row, binding, evidence(row), version) is None), None)
            if row is None:
                self.forget(scope)
                return {'job': None}
            job = self.jobs.get(scope)
            if job is None or job.departure != row or job.version != version:
                job = self.jobs[scope] = Job(row, version)
            else:
                job.reads.clear()
            return {'job': {'id': job.id}}

        job = self.jobs.get(scope)
        if not job or job.id != msg['jobId'] or job.version != version or job.departure not in rows:
            raise ValueError('School departure job expired')
        row = job.departure
        if action == 'school_read':
            tool = msg['tool']
            if tool == 'school_calendar':
                data = {'startsAt': row.starts.isoformat(), 'now': now.isoformat()}
                if version == 2:
                    data['endsAt'] = row.ends.isoformat()
            elif tool == 'school_commute':
                data = {'mode': row.mode, 'minutes': row.minutes}
            elif tool == 'school_weather':
                if version == 2:
                    forecast, choices, clothes = evidence(row)
                    job.reads['evidence'] = (forecast, choices, clothes)
                    data = {'forecast':forecast, 'clothingByChoice':clothes}
                else:
                    data = read_weather()
            else:
                raise ValueError('Unknown school read tool')
            job.reads[tool] = data
            return {'data': data}

        if action != 'school_result' or not set(TOOLS) <= job.reads.keys():
            raise ValueError('School departure sources were not read')
        choice = msg['choice']
        if version == 2:
            options = job.reads['evidence']
            decision = (choice, msg.get('clothing'))
        else:
            options = weather_options(job.reads['school_weather'])
            decision = choice
        if not supports_decision(options, decision, version) or not supports_decision(evidence(row), decision, version):
            raise ValueError('School departure inputs do not support the choice')
        self.results[(binding.device, row)] = (binding, version, decision)
        self.forget(scope)
        return {'recorded': True}

    def snapshot(self, now, binding, read_weather, version=1, read_forecast=True, *, confirmed_away=None):
        visible = []
        for row in self.eligible(now, version):
            options = self.plan(row, now, read_forecast) if version == 2 else weather_options(read_weather())
            decision = self.result(row, binding, options, version)
            if version == 2:
                forecast, choices, _ = options
                choice, clothing = decision or (next(iter(choices)), None)
            else:
                choice = decision or options[0]
            leave = row.departure_at(choice)
            lead = LEAD
            detail = {}
            if version == 2:
                detail = {'weather':forecast, 'clothing':clothing}
                if choice == 'bus':
                    route = self.routes[row.key]['bus']
                    bus = choices[choice]
                    leave, lead = bus['leaveAt'], BUS_LEAD
                    detail['bus'] = {key:bus[key].isoformat() for key in ('outboundAt','returnAt','homeAt')}
                    detail['bus'].update(line=route['line'],homeStop=route['home_stop'],schoolStop=route['school_stop'])
                elif choice == 'walk_umbrella':
                    leave = row.starts - timedelta(minutes=self.routes[row.key]['rain_walk_minutes'])
                    lead = BUS_LEAD
            until = min(leave + (timedelta(minutes=1) if choice == 'bus' else GRACE), row.starts, self.fresh_until)
            if leave - lead <= now < until and not (confirmed_away and confirmed_away(row)):
                visible.append({'label':row.label,'mode':row.mode,'choice':choice,
                                'leaveAt':leave.isoformat(),'until':until.isoformat(), **detail})
        return sorted(visible, key=lambda row: row['leaveAt'])[:4]
