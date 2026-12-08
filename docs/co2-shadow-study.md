# CO₂ return-home study

Compare the existing threshold policy (A), a contextual rule (B), and on-device
Qwen (C) for one room around planned school returns. Home Assistant observes the
sources and records decisions. Frame Pilot evaluates numeric snapshots with its
prepared local model. In this phase the study runs silently and makes no device calls.

## Configure one study endpoint

Start with the [CO₂ pilot](co2-proposal.md) configuration on one YAML endpoint.
Set its threshold and sustained period before collecting evidence. Add
`shadow_study` under `co2_proposal` on that endpoint:

```yaml
shadow_study:
  calendar: calendar.demo_school_returns
  window: binary_sensor.demo_ventilation_window
```

By default, use a dedicated HA calendar with one timed return event per
afternoon. Its start represents the earliest planned arrival.

To use timed school blocks in an existing shared calendar, add
`event_end_titles` to `shadow_study` with the exact titles to use:

```yaml
shadow_study:
  calendar: calendar.demo_household
  window: binary_sensor.demo_ventilation_window
  event_end_titles:
    - School A
    - School B
```

HA compares titles case-insensitively and uses the last matching end on each
local date as the planned return. It ignores all-day events and other titles.
Remove cancelled blocks from the calendar. HA retains only the selected return
times. Frame receives numeric facts without titles or event details.

Set
`co2_proposal.sensor` to the CO₂ sensor at the measurement location and
`shadow_study.window` to the opening used to ventilate that space. They may be
in different HA areas, such as a hallway and an adjoining room. The
floor plan describes their locations. This endpoint configuration defines
which opening the study observes for that measurement. Check the CO₂ response
under normal conditions before relying on the pairing, including the position
of any interior door along the airflow path. The reading describes the
measurement location.

The default states are `off` for closed and `on` for any nonclosed position.
For a sensor with distinct states, set
`closed_state`, `tilted_state` and optionally `open_state` to its reported
values. Quote YAML state strings such as `"off"` and `"on"` when overriding.

Use one paired Frame Pilot installation with an approved HA user who can read
the three sources. Keep the same app version throughout the study. Prepare the
app's local models and leave Frame Pilot active during the evaluation windows.
Voice interaction has priority. A closed app,
revoked pairing, voice activity or an unprepared model can leave a missing C
result. The study replaces the ordinary CO₂ proposal card on that endpoint.
Removing `shadow_study` and restarting HA restores that workflow.

## Schedule and evidence

- HA takes a snapshot at 45, 30 and 15 minutes before the scheduled start.
  Each slot has a two-minute deadline. A snapshot can be evaluated when the
  window is closed and fresh, continuous CO₂ reports span at least 15 minutes.
  HA scales the observed change to 20 minutes. It also records how long it has
  observed the window closed and the rate of sustained high CO₂ in up to seven
  earlier complete windows whose local return times are within one hour.
- B offers if CO₂ already reaches the threshold, extrapolating a rising trend
  reaches the threshold within 30 minutes, or at least half of a minimum of
  three comparable windows had sustained high CO₂. C gets the same snapshot
  and records `show`, `wait` or `skip` with bounded reason codes. HA verifies
  the reasons against the job's facts. The report scores each arm's first
  offer and uses the time HA received C's decision. A reacts once sustained
  high CO₂ has occurred.
- An episode covers 45 minutes before the return through 60 minutes after its
  scheduled start. The target is the first report of a sustained high period
  supported by subsequent fresh samples. Opening or tilting the window records
  an intervention. Sensor gaps, schedule changes or a missing slot can make the
  episode incomplete. HA keeps at most 90 episode summaries in its private
  storage. Active episodes need fresh observation after a restart. Changing
  source mappings, thresholds or time zone starts a new dataset.

## Read the comparison

In HA **Developer Tools → Actions**, run `domosenso_frame.co2_shadow_report` as an
administrator. Check `episodes.comparable` and `episodes.missing_model` first.
Complete, nonintervened episodes with a missing eligible C result count separately.
A valid model `skip` counts as a decision. Each arm reports:

- `early` for offers at least 15 minutes before the start of a sustained high period.
- `late` for other offers on positive episodes.
- `missed` for sustained high CO₂ without an offer.
- `unnecessary` for offers without sustained high CO₂.

`advance` requires at least 20 comparable windows, at least three more early
offers for C than B and no increase in unnecessary offers. Use that result to
decide whether to test showing proposals to residents. That next phase records
the resident's choice and the observed window position plus the fresh CO₂ result
after the existing timer.

## Verify on isolated HA

```sh
docker run --rm --entrypoint python -v "$PWD:/src:ro" \
  ghcr.io/home-assistant/home-assistant:2026.9.2 /src/tests/co2_shadow_ha_smoke.py
```

Pass `--event-ends` after the script path to verify the shared-calendar setup.

## Enable the on-demand Home status screen

Set `home_status: true` under the existing `shadow_study` YAML mapping and
restart HA. The shadow comparison continues with its original dataset. The
paired Android client must support Home status v1 and have its local model
prepared. Open **Home status** in Controls or say “Hey Domo, tell me the status”
with the foreground wake feature enabled.

For the HA web client, add `/domosenso_frame/home-status-card.js` as a JavaScript
module resource and place the following manual card in a dedicated Lovelace
view. The card only reads current status. Residents record feedback through
the paired native screen.

```yaml
type: custom:domosenso-home-status
endpoint: frame
```

Before a return HA can request an analysis based on a fresh trend that reaches
the configured threshold within 30 minutes at the observed rate. A reading
already at the threshold can also qualify without an upcoming return.
The model prioritizes those observations, the known window position, and a
comparable prior outcome when one exists. Recommendations expire after ten
minutes or when material facts change. Defer hides the suggestion for 15
minutes. If a resident marks a ventilation attempt, HA looks for a measured
opening within five minutes and a fresh follow-up reading after 15 minutes.
No opening or interrupted measurement leaves no verified outcome.

The local HA store retains at most 30 outcomes for 90 days. Context is scoped
to the configured sources and does not include calendar titles or voice
recordings. Disable the screen by removing `home_status` and restarting HA.
Remove the Lovelace card if installed. Pass `--home-status` to exercise the
opt-in protocol in the isolated HA smoke test.

### Home status v1 wire contract

The selected endpoint advertises `homeStatusVersion: 1`. Pass `version: 1`
with the following authenticated `domosenso_frame/` commands. Device
operations require the existing approved grant and read access to all three
input entities on every request.

| Command | Additional fields | Result |
| --- | --- | --- |
| `home_status` | None | Current snapshot |
| `home_status_snapshot` | `endpoint` | Same snapshot for a browser user with the three source permissions |
| `home_status_job` | None | `{job: null}` or a job with `id` and `facts` |
| `home_status_result` | `jobId`, `decision`, `reasons`, `remember` | `{recorded: true}` |
| `home_status_feedback` | `recommendationId`, `action` | Current snapshot after `ventilated` or `defer` |

A snapshot has `version`, `state`, `label`, `observedAt` (ISO time or
null), `window` (closed, tilted, open or null), and `facts` (object or
null). States are `unavailable`, `monitoring`, `analysis`, `suggestion`,
`ventilating` and `deferred`. Facts contain integer `ppm` and
`thresholdPpm`, and nullable integer `change20mPpm` and `minutesToReturn`.
Jobs have the same facts with non-null trend, plus nullable integer
`lastVentilationDropPpm` and `lastVentilationMinutes`. A result has a
decision of show, wait or skip, up to three unique reasons selected from
`rising`, `near_threshold`, `return_soon`, `ventilation_memory`, and
boolean `remember` (only allowed with show).

The snapshot also contains nullable `recommendation` (id, reasons,
remember, createdAt and expiresAt), `feedbackId` for a recordable suggestion
or observed opening, `remindAt`, `lastVentilation` (at, dropPpm and minutes)
and boolean `trackingVentilation`. Treat recommendation IDs as connection
scoped and refresh after an expired response. Positive `dropPpm` means the
reading fell. Use the status job separately from the existing shadow slot
and give the shadow slot and interactive voice priority.

### Optional Home Profile context

Set up the DomoSenso Home Profile component and enable sharing in its
administrator editor. The bridge advertises `homeStatusContextVersion: 1`
alongside `homeStatusVersion: 1` when Home Status is enabled on the endpoint
and the local provider is loaded.

A client that supports context sends `version: 2` to `home_status`,
`home_status_job`, `home_status_result` and `home_status_feedback`. Snapshot
and feedback responses have `version: 2` and a nullable `context`. A job
retains `id` and `facts` and adds nullable `context`. The paired connection
that obtains a contextual job submits its result and feedback. The result
accepts a nullable `observation` whose initial code is
`recurring_ventilation`. The bridge checks the current profile, phase,
evidence, grant and source permissions before forwarding a suggestion.
Profile activity can record a positive CO₂ decrease after Home Assistant
measures the outcome of a reported opening. Administrators review suggested
patterns in Home Profile.

Browser cards keep the version 1 snapshot. Sharing is optional, and the
quiet comparison and ordinary Home Status records continue independently.

To run the isolated v2 smoke test with both integrations, set
`PROFILE_COMPONENT` to the full path to the installed or checked-out
`custom_components/domosenso_home_profile` folder, then run:

```sh
docker run --rm --entrypoint python -v "$PWD:/src:ro" \
  -v "$PROFILE_COMPONENT:/profile:ro" ghcr.io/home-assistant/home-assistant:2026.9.2 \
  /src/tests/co2_shadow_ha_smoke.py --home-profile /profile
```

## Scheduled paired Home Status agent

Set `home_status_agent: true` beside `home_status: true` in `shadow_study`
for the selected Frame endpoint, and install the optional DomoSenso Home
Profile provider. An older client can still read Status or use the quiet
study. A compatible Frame Pilot negotiates `homeStatusAgentVersion: 1`
and evaluates agent jobs using its local Qwen.

Home Assistant schedules a job every 30 minutes with current data, even
when CO₂ is normal, or when the window changes position, CO₂ moves at least
100 ppm, the threshold is crossed, the trend changes substantially, or a
school return or profile routine approaches. CO₂ and routine changes have
a thirty-second cooldown. A window change invalidates earlier jobs at
once. Stale CO₂ and unavailable window positions block a new assessment.
Unavailable calendar data leaves return timing out of the assessment.

Set `agent_interval_minutes` (5–240) in `shadow_study` to change the regular
interval. Each job runs the paired Frame's local Qwen twice, and Frame keeps
the model in memory for two minutes after the last job. A short interval
keeps about 2.5 GB in use on the Frame device most of the time.

Both arms receive the same readings. Only the profile arm receives an
authorized profile projection. Both decisions and the paired device's
reported display state are saved in the integration's private HA store.
A rejected or missing decision appears as unavailable in Studio. The
administrator's endpoint-specific report includes up to 288 comparisons,
newest first, with source data and validated decisions. It stores no
household projection or raw model response. A successful contextual
recommendation can appear in Home Status with the existing defer and
sensor-verified feedback. Window control stays with the household.

Use the isolated smoke test for bridge verification. With a Home Profile
integration checkout at `$PROFILE_COMPONENT`, run:

```sh
docker run --rm --network none -v "$PWD:/src:ro" -v "$PROFILE_COMPONENT:/profile:ro" \
  --entrypoint python ghcr.io/home-assistant/home-assistant:2026.9.2 \
  /src/tests/co2_shadow_ha_smoke.py --home-profile /profile --home-agent
```

### Native agent transport

An approved Frame can negotiate `homeStatusAgentTransportVersion: 1` and call
`domosenso_frame/home_status_agent_session` (`version: 1`) on its paired
WebSocket. The result contains an opaque `token` and `expiresIn` in seconds.
The token lives in memory for up to 24 hours and is replaced when the same
approved device mints a new session. Use HTTPS or local loopback to renew it.

Use `POST /api/domosenso_frame/home_status_agent` with the
`X-DomoSenso-Agent-Token` header and an `application/json` body up to 1 KiB.
The body contains `version: 1` and `action: "job"`, or uses
`action: "result"` with the existing paired decision fields. The route
returns `{"job": ...}` or `{"recorded": true}`. Home Assistant checks the
current user, source permissions, approved device and endpoint for each call.
A paired token authorizes job and result requests for enabled advisors. A
recommendation from the native transport is available in the regular Status and feedback endpoints
to the same approved device, user and endpoint. Frame Studio continues to
read the administrator-only history through its existing WebSocket call.

The isolated smoke command above also accepts `--native-agent` in place of
`--home-agent` to exercise HTTP transport, rotation, revoke and pairing.

### Home Status insights

An endpoint with the agent enabled advertises `homeStatusInsightsVersion: 1`.
Paired clients can request Status or send Status feedback with `version: 3`.
The snapshot adds the latest scoped decision, the next scheduled assessment,
authorized weather, mapped window label, recent CO₂ trend and an optional
explicitly mapped PM2.5 reading. The trend has up to 12 points from the last
30 minutes. The PM2.5 label is the configured source label.

Agent jobs and results support `version: 2` over the existing WebSocket and
native HTTP channel. Session mint remains at version 1. Version 2 jobs hold
one weather snapshot for both comparison arms when the caller can read its
source. A fresh mapped weather entity supplies conditions, temperature
and humidity. Explicitly mapped outdoor sensors can fill absent observations.
Grounded cold or wet weather adds reasons to the comparison and to the
latest decision. An actionable ventilation suggestion requires an indoor
reason and a closed window.

Each new comparison records a threshold decision calculated on its exact
sample. The baseline suggests airing when the window is closed and CO₂
reaches the configured threshold. The report includes weather when that
assessment used it. The legacy Status versions retain their wire shape and
legacy recommendation reason codes.

### Lighting advice

To add lighting advice, enable the scheduled Home Status agent and add a
`lighting_advisor` mapping under the same endpoint's `shadow_study`:

```yaml
lighting_advisor:
  label: Reading lamp
  light: light.reading_lamp
  illuminance: sensor.reading_area_illuminance
  lux_threshold: 200
  # Optional. Use a direct presence or occupancy binary sensor.
  presence: binary_sensor.reading_area_occupancy
```

Use an illuminance sensor reporting `lx` in the area served by the selected
lamp. Leave `presence` out when the area has no direct presence sensor. A
lamp-off lux observation must be reported after at least 60 continuous seconds
with that lamp off and is valid for 15 minutes. It measures the ambient light
available without the selected lamp at that sensor. The observation is kept in
memory and collected again after Home Assistant restarts. The default threshold
is 200 lx. A current, direct presence reading can support advice once the area
has been empty for 15 minutes and the source has reported within 30 minutes.
A missing, invalid, stale or inaccessible presence reading displays as unknown.

`homeStatusLightingVersion: 1` enables paired Home Status and feedback
`version: 4`, which adds nullable `lighting`. The agent uses the separate
`home_status_lighting_job` and `home_status_lighting_result` WebSocket commands,
or JSON `lighting_job` and `lighting_result` actions on the paired native route.
Both use `version: 1`. Pending jobs expire after two minutes. Advice lasts up
to five minutes while the lamp stays on and its reason remains supported. The
bridge checks the approved pairing, the relevant source read permissions and
current evidence. Advice is informational, and light control remains with the
household. Lighting jobs run independently of CO₂ analysis and its report.

Use `--lighting-advisor` in the isolated smoke command with the Home Profile
component mounted to verify the paired routes and the lamp-off readings.

### Optional 48-hour plant trial in Home Status

Under the selected endpoint's `co2_proposal.shadow_study` with `home_status: true`,
set `plant_trial` to a mapping with `label`, `current_label`, `candidate_label`,
`current_lux`, `candidate_lux`, `candidate_temperature`, and `min_temperature_c`.
Map three distinct sensors with units `lx`, `lx`, and `°C`. The local Recorder
must retain all three series for at least 48 hours and keep recording during the
trial. Start in the paired native Home Status after positioning the candidate
probe. Access is checked against the selected Frame and all three sensors.

HA persists the start and the outcome across restarts. It compares median lux
in matched 15-minute slots from 08:00 to 16:00 local time. The minimum reading
is taken over the whole 48 hours. Readings can carry forward for 45 minutes.
At least 75% of the matched daylight slots and of the thermal slots are required.
A positive result requires both a candidate minimum above the configured limit
and a light gain of at least 20% and 30 lx. This tests the two measured positions.
Measured lux can include lamp light. The trial does not move or control anything.

### Daily plant audit

On a paired endpoint already using the Home Status agent, add a
`plant_audit.profiles` map under `co2_proposal.shadow_study`. Map each plant
entity ID to `species`, `care` and `cold_limit_c`. Care notes can be edited
locally. Cold limits are installation screening thresholds. The bridge finds
plant entities marked `domosenso_plant: true` with mapped light, temperature
and moisture sensors. A missing profile appears as a species to identify.

Recorder must retain at least seven completed days of light and temperature.
The bridge compares matching daytime readings between 08:00 and 16:00 and
screens alternatives using night minima (00:00–07:00 local time). At least
four comparable days and 75% coverage per included window are required.
A brighter alternative needs both a 30 lx and 30% gain and matched improvement
on at least 75% of those days. Measurements describe sensor positions and
can include artificial lighting. The bridge also reports fresh soil moisture.

The paired local model reads one plant at a time after higher-priority work
and chooses from measured alternatives. HA checks its action against the issued
job and persists the completed report. The next round becomes due 24 hours later.
This reuses the paired agent lease and its foreground renewal and powered
screen-off behavior. The audit never calls device services.

An optional `plant_audit.window_exposure` compares local Recorder temperatures near a
window marked on a Floorplan dashboard. Configure `window` (the linked binary sensor),
`outside_temperature` (a Celsius sensor), `label`, and optionally `dashboard` (default
`floorplan`) and `radius_m` (default 3). Pots must have explicit plant points on that
dashboard. The audit uses 20-minute changes over the latest 14 days, comparing similar
clock times and outside and starting temperatures. It only offers moving a pot during
cold airing when at least three matched pairs show consistent extra cooling and a
reading reaches the configured species threshold. More evidence permits a comparison
between cooler and milder outside temperatures. Its verdict describes the probe and
the available evidence. It performs no service calls.

Older Frame clients can continue the original plant audit. Compatible clients receive
the new evidence and can return the additional suggestion through the scoped agent
session. The house keeps its own sensors, plan and labels.


For the **Plants on the floor plan** view, pair a compatible Frame and place pots
in the Floorplan editor using their audited plant entities. The bridge reads the
dashboard configured for window exposure, or `floorplan` by default. A plant's
`entity_picture` can reference a local JPEG, PNG or WebP under `/local/`. The paired
read combines the saved audit with current positions and photos, including the
measured destination when Qwen selected a move. Plants remain available in the
detail panel when a position or photo is missing. Older clients retain their
original audit view.
