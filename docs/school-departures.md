# School departure reminders in Frame Pilot

The pilot uses the paired Home Status agent and its existing calendar source.
Configure it in the endpoint's `co2_proposal.shadow_study` mapping. Home Status,
its agent and the Home Profile integration must already be active. The device
must have a paired Android Frame build with school departure support and native
agent transport (local loopback or HTTPS). Only that configured endpoint opts in.

```yaml
home_status: true
home_status_agent: true
school_departures:
  'Alex school':
    label: Alex
    mode: bike
    minutes: 16
  'Sam school':
    label: Sam
    mode: scooter
    minutes: 12
```

Keep real event titles and family details in the installation configuration.
Use the calendar event's start as the arrival target. The agent ignores all-day
events and titles outside this mapping. The commute time should include any time
needed to get to the classroom from the entrance. Supported modes are `bike`,
`scooter` and `walk`. HA's mapped outdoor weather is an observation, so no route,
forecast, address or location service is needed.

Qwen chooses the order of narrowly scoped reads for the next school departure.
It receives the start time, transport mode, duration and current conditions,
without the calendar entity ID, event text or display name. The model selects
ordinary departure, five minutes extra for rain, or checking the route or
alternative transport in adverse conditions. The bridge requires read permission,
verifies the recommendation against the current inputs and computes the actual
departure time. It holds the decision in memory until the short display window
ends. In that window HA supplies a basic reminder using the calendar, configured
travel time and applicable weather rules, including while the model is unavailable.
An accepted model decision can refine the reminder. A forecast refresh updates
the displayed conditions and retains the decision while both travel and clothing
choices are still supported. A stale calendar or revoked pairing suppresses the
reminder. No generic HA service invocation is exposed.

After changing the mapping, run HA's configuration check and restart HA. Verify
that the paired endpoint shows a reminder before a fictional timed test event
using an authorized test installation. Confirm that removing or cancelling the
event removes the reminder, and that reminders expire after departure. Remove
`school_departures` and restart HA to disable this pilot independently.

## Hourly forecast and alternative commute

Set `school_forecast: true` beside `school_departures`, and map a weather entity
that supports hourly forecasts under the endpoint's `display.weather`. The
bridge looks at the forecast for the trip before each timed school block and
after its end. A separate afternoon block thus preserves a natural lunch
return. Heavy precipitation is at least 4 mm/h or a provider's pouring
condition. Hazardous conditions receive a route check. Unavailable time
windows remain visible as unavailable.

Any route can declare `rain_walk_minutes` for walking under an umbrella and
`bus` with `line`, `home_stop`, `school_stop`,
`home_walk_minutes`, `school_walk_minutes` and `dates`. The last field is a
mapping from local service dates to `outbound` and `return` arrays containing
departure and arrival minutes after midnight. A bus suggestion needs a
usable journey in both directions. Home and school walk times should also
include time to board and get to class. The file contains planned services.
The renderer deliberately leaves out bus times if a service date is absent.

In heavy rain HA offers every alternative the route declares: the bus when a
usable journey exists, and the umbrella walk when `rain_walk_minutes` is set.
Light rain keeps the regular route, with extra time. A household that prefers
one alternative per route sets `heavy_rain` to `bus`, `walk_umbrella` or
`none`. The chosen alternative must be declared on that route, and `none`
leaves only the route check. Frame chooses among the offered choices only.

To prepare the dated timetable from public GTFS static, run
`python3 scripts/school-gtfs.py --help`. Download the operator's current feed
and refresh the private file when the operator publishes a new timetable.
The extractor handles regular services and documented exceptions. There is no
external trip query using a household calendar. Frame uses the forecast's
temperature and weather class and asks Qwen to choose one short outfit tip
from the verified choices. Displayed times are computed in HA.

## Confirming that a pupil has left

A route may set `departure_confirmation` to a read-only HA sensor. Use `on`
only for an absence that the source has already confirmed. For Bluetooth
presence, debounce short losses and make the source unavailable while
the receivers are unhealthy. The sensor must expose an ISO 8601
`observed_at` attribute from the authoritative HA. The bridge requires
an authorized, non-restored observation no older than 90 seconds and
a local report no older than 35 seconds. The original reminder deadline
applies when the sensor cannot provide a live confirmation. This signal
is applied in Home Status without sending location or presence to Qwen.
