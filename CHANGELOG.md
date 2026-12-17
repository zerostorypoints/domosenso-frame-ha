# Changes

## 0.10.0 — pending release

- Optionally collect local window and CO₂ observations, with a 15-minute
  comparison and monthly summaries. The new Home Memory section in Studio
  shows capture health. Authorized NG Air screens can request a 30-day
  comparison. See [setup and retention](docs/home-memory.md). No capture
  starts until an administrator enables it.

## 0.9.0 — pending release

- The music bar model gives each component with a HiFiSync drawing a `drawing` address: the
  `drawingUrl` from the HiFiSync integration with `?r=<drawingRevision>`. The address is passed
  only when it is HTTPS, names that component under `/api/component-drawing/v1/` and comes with a
  16-character hex revision. The bar (music-bar 0.2.0) fetches and draws the SVG itself; Home
  Assistant downloads nothing. An oversized model drops the drawings after the labels.

## 0.8.0 — pending release

- Add the music bar: a YAML `bars:` key under `domosenso_frame` that drives a separate ESPHome
  bar display (1920x480) for a HiFiSync-mapped media player. HA pushes a static model and live
  values to the node and turns the bar's play, next, previous and volume input into
  `media_player` calls.
- Add `sensor.<bar id>_listeners`, the number of people near the listening position, computed
  from up to three LD2450 radar targets. With a `pose` and a HiFiSync room that has a
  `listening` placement, the count is limited to the zone around that position and the sensor also
  reports `in_spot` and the people's room coordinates.
- The bar screen stays on while the player buffers between tracks; failed ESPHome calls to a
  disconnected bar are logged at debug, not as Home Assistant errors.
- Limit bar volume with a ceiling and a per-gesture change limit; switch the bar screen on, dim or
  off from the player state and the listeners count.
- Bar readings show numbers rounded: the reading's `precision`, else the entity's display
  precision in Home Assistant, else at most two decimals. A `readings:` entry can be
  `{entity, label, precision}` to name the value on the screen instead of the entity's name.
- Known limits: the listeners entity is written to the state machine only and is not in the
  entity registry; HiFiSync rasters are not used in this version; the bar's ESPHome firmware
  ships separately in the domosenso `music-bar` component.

## 0.7.0

- Add Home Status for paired frames: a silent CO₂ shadow study with calendar and window evidence,
  ventilation feedback and insights, and a paired local agent that runs each check with and without
  the Home Profile over a native transport. Add school departure reminders from the calendar, hourly
  weather and dated transit (`scripts/school-gtfs.py`), a daily plant audit from Recorder history and
  the floor plan, plant trials, and non-actuating lighting advice. All are opt-in under
  `co2_proposal.shadow_study`.
- School departures offer every heavy-rain alternative a route declares (bus or umbrella walk),
  whatever the travel mode. The new per-route `heavy_rain` (`bus`, `walk_umbrella` or `none`) keeps
  one. Previously only bike routes got the bus and only scooter routes the umbrella walk.
- Reassess an unchanged Home Status agent job every 30 minutes instead of every 5, and add
  `agent_interval_minutes` (5–240) to `shadow_study`. Window, CO₂ and routine changes still start a
  job at once. Each job runs the paired Frame's local Qwen twice, so a 5-minute interval kept it in
  memory most of the time.
- Open the optional DomoSenso Home Profile editor in Frame Studio. Compatible paired Home Status
  clients can use scoped context and submit evidence-backed ventilation suggestions for review.

## 0.6.0

- Add opt-in photo album management for paired frames through `domosenso_photos` 0.2.0 or newer:
  list, add (with optional password), remove and re-sync albums, and save Ramka's album choice.
  Opt in per panel with the `photo_albums` endpoint key or the options flow of UI-configured panels
  (validated like the YAML key);
  failures return fixed WebSocket error codes. The album password goes only to `domosenso_photos`.
- Known limit: Home Assistant's `homeassistant.components.websocket_api` DEBUG logging writes every
  received WebSocket command unredacted, so keep that logger at its default level.

## 0.5.0 — pending release

- Offer optional HiFiSync pages in the existing Studio layout, with the Studio 0.2.7 renderer.
- Give opted-in, paired Ramka 0.21.0 dashboards the scoped System and Room drawings for the mapped playing source.

## 0.4.1 — pending release

- Add opt-in HiFiSync Studio system and room views through the separately installed
  HiFiSync Home Assistant integration. The integration token stays in HiFiSync;
  Frame receives only the permitted player's bounded presentation snapshot.
- Support optional equipment drawings and a music playlist with manual navigation
  and an optional read-only pause helper. Older clients keep a compatible layout.
- Bundle the matching Frame Studio renderer 0.2.6. Existing templates and source
  mappings are preserved; apply a HiFiSync template explicitly to use the views.


## 0.4.0 — pending release

- Add versioned read-only assistant capabilities and bounded typed answers for the catalog's
  supported domains. Real availability depends on explicit mappings, source permissions,
  freshness and assessment policy.
- Load component definitions and private source bindings only when their provenance matches
  the installed DomoSenso inventory. No automatic grants or actuator commands.
- Add Polish/English **Assistant sources** to select verified component sources and descriptions;
  retain explicit manual adapters for vanilla HA. Preserve pairing and existing mappings.
- Separate exact selected source identities from labels and thresholds, so compatible metadata
  updates propagate without an APK, while reassigned/new sources require renewed selection.
- Include direct TP-Link/Ruuvi source evidence and qualified unavailable/stale answers.

### Update and rollback

Back up the integration and its configuration before updating. Replace integration code and
restart HA; existing mappings and grants remain valid. Install/render matching assistant
component releases using compatible DomoSenso tooling before selecting component sources.
Calendar and presence retain explicit sensitive opt-ins. No HA profile, dashboard preference,
helper or automation setting needs to be changed to enable this bridge.

Older bridge versions cannot read `assistant.component_sources`. If reverting after using that
field, restore the compatible pre-upgrade integration backup and mapping state together. An
empty selection is still explicit; deleting selections is not a downgrade migration. Do not
edit `.storage` or silently discard mappings.

### Evidence and limits

109 Python tests, nine DOM tests, fresh HA 2026.9.2 bootstrap/registered-handler acceptance with
compiled fictional component metadata, and Polish/English Android parser/formatter fixtures.
These are not full WebSocket reconnect, physical voice, or whole-catalog hardware acceptance.
The Android app and AI models are distributed separately.
