# DomoSenso Frame for Home Assistant

![DomoSenso Frame](custom_components/domosenso_frame/brand/icon.png)

Free, local Home Assistant integration for DomoSenso Frame: configure data sources,
arrange screens in Frame Studio and approve Android tablets using a six-digit code.
Works with DomoSenso installations and vanilla Home Assistant. The Android/AI app
is maintained separately; this repository contains no app binaries or AI models.

**Version 0.8.0 is a pending alpha/pilot release. Requires Home Assistant 2026.9.2 or newer.**

This development branch adds component-backed assistant answers and an explicit source-selection
panel. The published HACS release remains unchanged until this branch is reviewed and released.
See [assistant setup, compatibility and verification](docs/assistant.md).
Opt-in [shared timers and HA time answers](docs/timers.md) are available on this
development branch, with explicit helper mappings, write grants and alarm targets.
Optional [Home Memory](docs/home-memory.md) measures CO₂ changes while a window is open and provides a rolling comparison for NG Air.
An opt-in [guided ventilation pilot](docs/co2-proposal.md) uses fresh CO₂ readings
and a shared HA timer to offer a decision in the classic Ramka dashboard.

## Install through HACS

1. In HACS, open the three-dot menu → **Custom repositories**.
2. Add `https://github.com/zerostorypoints/domosenso-frame-ha`, type **Integration**.
3. Find **DomoSenso Frame**, download it and restart Home Assistant.
4. Open **Settings → Devices & services → Add integration → DomoSenso Frame**.
5. Choose a name, language and optional temperature, air, weather, calendar and media
   sources. You can leave sources empty and map them later in Frame Studio.

[Open the repository in HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=zerostorypoints&repository=domosenso-frame-ha&category=integration)

This is a HACS custom repository, not a listing in the HACS default catalog.
Installing files in HACS and adding the integration in Home Assistant are separate
steps. HACS must already be installed. No terminal or YAML editing is needed for
new basic installations. Back up HA before upgrading an existing installation.

## Pair an Android tablet

1. Install the DomoSenso Frame Android pilot app, enter your HA address and sign in
   directly to HA with a dedicated ordinary tablet account.
2. Select the panel. The tablet displays a six-digit pairing code.
3. On another device, an administrator opens **DomoSenso Frame → Devices and pairing**
   in HA, compares the panel and code, then approves the request.
4. Select **Show frame** on the tablet. AI preparation is optional and independent
   of display pairing. Android 0.6.0 was used for the onboarding acceptance test.

The device grant is bound to the tablet's key, HA user and panel. It survives normal
restarts and can be revoked by an administrator. Grants restrict the bridge API;
they do not narrow the existing permissions of the HA account used on the tablet.

DomoSenso component metadata provides mapping suggestions. Vanilla HA uses the
same entity selectors. Suggestions never grant access automatically; the
administrator chooses the sources. Raw air readings do not imply health thresholds.

## Optional presence radar

Choose a presence sensor and, optionally, a distance sensor when configuring the
integration. You can edit the mapping later in **DomoSenso Frame → Template Studio
→ Map sources → Radar**, including for an existing YAML endpoint.

The default near threshold is 1.5 m, with a 0.25 m hysteresis to avoid repeated
switching at the boundary. Absence dims the screen after 300 seconds. Unavailable
or unknown readings do not count as absence; they cancel pending dimming and return
screen control to Android, preserving active manual/voice controls. Presence alone can wake/dim; distance
adds near/far controls behavior. All selections remain explicit and permission checked.

Android 0.7.0 receives radar events while its process and HA connection are alive.
The normal frame is full screen; a small **Kontrolki** button opens connection,
voice and display controls. Near detection can open controls automatically; moving
away closes only controls opened by the radar. Manual controls and voice remain
under the user's control. Long sleep, process death and reboot recovery are not
promised by this pilot.

Existing Home Assistant automations keep their ownership. If an older frame setup
launches HA Companion, its launcher must be reviewed before using the Android
Frame app as the display client. Mapping a radar does not disable or rewrite those
automations automatically.

## Waking a sleeping display (unreleased)

Android may suspend the dashboard connection after the screen turns off.
Update both the Frame integration and Android app, restart Home Assistant,
then open the paired panel once. Use HTTPS for a LAN server or loopback HTTP
for a same-device server. Configure local display hours in the app and leave
the tablet connected to power. A previously approved panel can reconnect
without a new pairing code.

During display hours the sleeping app can receive a direct
`domosenso_frame_event` with `kind: screen`, `action: wake` and the paired
`endpoint`. Keep the presence decision, manual pause and quiet hours in
the sending automation. Reconcile periodically while occupied to cover
brief connection gaps. Studio radar snapshots still use the dashboard
and its entity permissions. Older clients keep their existing behavior.

The paired WebSocket issues a separate in-memory wake credential valid for
up to 24 hours. The native app uses it for a single-purpose long poll.
It cannot read entities or call HA services. Commands are delivered only
while listening. After a server restart, session expiry or Android process
termination, reopen the panel to reconnect if it has not resumed automatically.

To verify, let the powered screen sleep for several minutes. Trigger the
presence automation in its active window and check that the panel wakes.
Verify that quiet hours still prevent wake-up.

## Layouts and existing installations

Use **DomoSenso Frame → Template Studio** to map sources, arrange widgets on a grid,
save templates and apply them to the frame. Widgets indicate whether sources are
ready or still need mapping. See the [Studio guide](docs/frame-studio.md).

Existing YAML configurations remain supported and keep ownership of their endpoints;
the wizard will not create a second configuration over them. Advanced plant/photo
bindings and existing scheduler scripts remain optional YAML features. Only one
UI configuration entry is supported; multiple tablets can pair to its panel.

See [bridge and protocol details](docs/bridge.md) for advanced configuration.
The catalog-only exporter and test commands mentioned there belong to the
[DomoSenso source project](https://github.com/zerostorypoints/domosenso), not this
standalone distribution repository.

## Validation and support

The 0.3.0 source was tested on an isolated HA 2026.9.2 instance with fictional
sensors, including UI setup, restart persistence, ordinary-user tablet pairing and
automatic recovery after integration reload. Android onboarding tests ran on a TCL
tablet. Compatibility with every HA version, tablet or household is not guaranteed.

Report reproducible issues in this repository. Do not post tokens, passwords,
household configuration, calendar contents or other private data in issues.

## License and source

[Apache License 2.0](LICENSE). Initial integration source was exported from DomoSenso
commit `81eea61bebe972305a17e5576d04c6abdbe05604`. Packaging changes add installation
instructions, standalone repository links and HACS validation. Household data,
credentials, Android app code and AI models are excluded.

### Optional HiFiSync in Studio

Add the optional HiFiSync Home Assistant integration and bind a shared system to
a registered player. In **DomoSenso Frame → Template Studio**, open the Music
source mapping for the paired panel, select the same player and save
**Show System and Room**. Studio shows the linked system and room before
playback. A compatible Frame client supporting `hifisyncStudioVersion: 1`
adds those pages to its music rotation using the existing template.

For YAML endpoints, `hifisync: true` can set the initial default and
`studio.media.entity` can set the player:

```yaml
domosenso_frame:
  endpoints:
    - id: listening_frame
      name: Listening frame
      dashboard: /lovelace
      display: {}
      hifisync: true
      studio:
        media:
          entity: media_player.example
        runtime:
          paused: input_boolean.example_paused
```

The optional `runtime.paused` mapping points to an existing `input_boolean` and
requires the frame user to have read permission. When it is on, HiFiSync Music
rotation pauses; manual navigation still works, and the current screen resumes
with its full duration when the helper turns off. No helper or write action is created.
On the Room screen, selecting a speaker, rotating or zooming holds navigation
for 30 seconds after the last interaction. The automatic rotation resumes with
the remaining page time. Manual page navigation clears the Room hold.

An explicitly saved HiFiSync setting overrides the YAML default. Reload or
restart Home Assistant after changing YAML. Clients using the earlier
`hifisyncVersion: 1` pilot continue to use their applied HiFiSync template.
Only the mapped player's locally supplied snapshot is shared, subject to the
user's read permission and the device grant. Without a valid projection or
compatible client, Now Playing remains available. Older clients receive a
filtered template without the new widgets. Revoking pairing, disabling the
endpoint option, or unloading HiFiSync stops subsequent bridge responses from
sharing its data. Token and system selection are managed by HiFiSync, not Frame.

### Optional HiFiSync in the regular Ramka dashboard

Ramka 0.21.0 can show the same System and Room drawings beside its original
Now Playing view. Keep the app paired and select its regular HA dashboard.
Use the same player mapping and panel switch described above, then opt in
through the Ramka component inputs. The app keeps the existing dashboard
and the HiFiSync token stays in the separately installed integration.

## Photo albums on the frame

A paired frame can show the photo albums of the separately installed `domosenso_photos`
component and let the person at the tablet add, remove and re-sync Synology Photos share
links and choose which albums Ramka displays. The feature is off for every panel until an
administrator opts that panel in.

Prerequisites:

- `domosenso_photos` 0.2.0 or newer, loaded in the same Home Assistant.
- Ramka's photo album choice: `sensor.<prefix>_photo_albums` (attributes `available`,
  `chosen`, `all`) and `script.<prefix>_photo_albums_set` (fields `chosen`, `all_albums`).
- A Frame Android app build that supports photo albums (the profile advertises
  `photoAlbumsVersion: 1`).

Opt in a YAML endpoint with a `photo_albums` key:

```yaml
domosenso_frame:
  endpoints:
    - id: living_room
      name: Living room frame
      dashboard: /lovelace
      display: {}
      photo_albums:
        entity: sensor.ramka_photo_albums
        script: script.ramka_photo_albums_set
```

A panel created in the UI opts in through **Settings → Devices & services → DomoSenso Frame →
Configure**: switch on **Album management on this frame** and select the Ramka album choice
sensor and script (prefilled when exactly one matching pair exists). Reload the entry or restart
Home Assistant after changing YAML or options.

Commands (WebSocket type `domosenso_frame/<name>`, each with `version: 1`, `endpoint` and
`deviceId`):

| Command | Fields | Result |
| --- | --- | --- |
| `photo_albums` | none | `albums` and `ramka` (`available`, `chosen`, `all`; `null` when the sensor is missing; without an `all` attribute, `all` is true when nothing is chosen) |
| `photo_album_add` | `url`, optional `password` | `id`, `name`; checks the link first, the first sync runs in the background |
| `photo_album_remove` | `albumId` | `status` |
| `photo_album_sync` | `albumId` | `status: started` |
| `photo_albums_choose` | `chosen` (names), `all` | `status: saved`; accepts only names that are available or already chosen |

Failures arrive as the WebSocket error code, with a fixed message:

| Code | Meaning |
| --- | --- |
| `frame_denied` | no valid pairing for this endpoint, or the panel has not opted in |
| `photos_unavailable` | `domosenso_photos` missing, too old, unloading or failed |
| `invalid_link` | not a share link |
| `already_added` | the album is already on the frame |
| `wrong_password` | the album needs a password or the password is wrong |
| `unreachable` | the album cannot be reached |
| `unknown_album` | no such album id |
| `invalid_choice` | malformed choice or a name that is not available |
| `ramka_unavailable` | the Ramka sensor or script is missing |

Security model: only a paired, administrator-approved device holding a valid grant for the
opted-in endpoint can call the commands. Each panel opts in separately, and the frame's Home
Assistant user receives no administrator rights. An album password is passed only to
`domosenso_photos`; it is never returned, stored by the bridge or placed in a result, error
message or this integration's log lines.

Known limit: Home Assistant's own `homeassistant.components.websocket_api` DEBUG logging writes
every received WebSocket command unredacted, so with that logger at DEBUG an album password typed
on the frame appears in the HA log. Leave that logger at its default level.

## Music bar

A music bar is a separate ESPHome display (class `bar-1920x480`) that shows the playing track,
the HiFiSync system and room, readings and the people on the sofa. This integration builds the
bar's content from Home Assistant state and sends it to the node; the bar sends taps and volume
gestures back as events. The bar's ESPHome firmware ships separately in the domosenso
`music-bar` component; install it there.

Configure bars in YAML under the integration key, next to `endpoints`:

```yaml
domosenso_frame:
  endpoints:
    - id: living_room
      name: Living room frame
      dashboard: /lovelace
      display: {}
  bars:
    - id: living_room_bar
      node: music-bar
      player: media_player.living_room
      quality: sensor.living_room_stream_quality
      source: sensor.living_room_source
      details:
        - sensor.amp_temperature
      readings:
        amp:
          - sensor.amp_temperature
          - entity: sensor.amp_power
            label: Power
            precision: 0
      listeners:
        targets:
          - x: sensor.radar_target_1_x
            y: sensor.radar_target_1_y
          - x: sensor.radar_target_2_x
            y: sensor.radar_target_2_y
        pose: {x_m: 2.0, y_m: 0.5, rotation_deg: 0}
        zone: {width_m: 2.4, depth_m: 1.2}
        spot_radius_m: 0.5
      volume: {ceiling: 60, max_gesture: 10, step: 1}
      screen: {dim_level: 40, wake_s: 30, off_hold_s: 120}
      dwell: {component_s: 3, overview_s: 4}
      lang: en
```

At most 8 bars. A bar entry with an unknown key, a missing required key or an out-of-range value
is rejected when the configuration loads. `id` values must be unique.

| Key | Default | Meaning |
| --- | --- | --- |
| `id` | required | Lowercase letters, digits and `_`, starting with a letter, up to 40 characters. Names the listeners entity and tags the bar's events. |
| `node` | required | ESPHome node name (`music-bar`); `-` becomes `_` in the action names. |
| `player` | required | `media_player.*` entity the bar shows and controls. A HiFiSync-mapped player also supplies the system and room drawing. |
| `quality`, `source` | none | `sensor.*` entities shown as the stream quality and source. |
| `details` | none | Up to 16 `sensor.*` entities sent as extra readings of the current track. Unavailable ones are left out. |
| `readings` | none | Up to 32 components, each a list of up to 16 readings, sent per component. Component names are lowercase letters, digits, `_` and `-`. A reading is a `sensor.*` entity id, or `entity` with an optional `label` (1–40 characters, instead of the entity's name) and `precision` (0–6 decimals). Without `precision` the entity's display precision from Home Assistant applies; without one, a number shows at most two decimals. |
| `listeners` | none | Radar based people counting, see below. Without it the bar has no listeners and the screen never dims for presence. |
| `volume.ceiling` | 60 | Highest volume (0-100) the bar can raise to. |
| `volume.max_gesture` | 10 | Largest change (1-100) one gesture can make, up or down. |
| `volume.step` | 1 | Volume step (1-20) sent to the bar in its settings. |
| `screen.dim_level` | 40 | Brightness (0-100 %) when dimmed, sent to the bar in its settings. |
| `screen.wake_s` | 30 | Seconds (1-3600) a touch keeps the screen on. |
| `screen.off_hold_s` | 120 | Seconds (0-86400) the screen stays dimmed after the last listener left, before it turns off. |
| `dwell.component_s` | 3 | Seconds (1-60) per system component, sent to the bar in its settings. |
| `dwell.overview_s` | 4 | Seconds (1-60) for the overview, sent to the bar in its settings. |
| `lang` | HA language if `en`, `de` or `pl`, else `en` | Language of the bar's fixed texts. |

Keys under `listeners`:

| Key | Default | Meaning |
| --- | --- | --- |
| `targets` | required | 1 to 3 pairs of `sensor.*` entities holding an LD2450 target's `x` and `y` in millimetres. A target at 0, 0 or an unreadable value is ignored. |
| `pose` | none | Where the radar sits in the HiFiSync room: `x_m`, `y_m` (-100 to 100), `rotation_deg` (-360 to 360), optional `mirror_x` (default false). Needs a HiFiSync room with a `listening` placement; together they limit the count to `zone` and give `in_spot`. |
| `zone.width_m`, `zone.depth_m` | 2.4, 1.2 | Size (0.1-20 m) of the area around the listening position that counts as on the sofa. |
| `radar_zone` | none | Fallback without `pose` or a room with a `listening` placement: `x_min_mm`, `x_max_mm`, `y_min_mm`, `y_max_mm` (-20000 to 20000, each min below its max) of the area to count. With neither `pose` plus room nor `radar_zone`, every valid target counts. |
| `spot_radius_m` | 0.5 | Radius (0.05-5 m) around the listening position for `in_spot`. |

### Listeners entity

`sensor.<bar id>_listeners` (for example `sensor.living_room_bar_listeners`) exists only for bars
with `listeners`. Its state is the number of people counted (see `pose` and `radar_zone` above), or
`unavailable`, with no attributes, when every target entity is unavailable or unknown. Attributes:

- `in_spot`: how many people are within `spot_radius_m` of the listening position, or `null`
  unless `pose` and a HiFiSync room with a `listening` placement are available.
- `people`: a list of `x_m`, `y_m` and `distance_to_spot_m` (room metres, in 5 cm steps), present only
  under the same condition.
- `updated`: ISO timestamp of the last change.

It recalculates when a target changes, at most twice per second, and once a minute, and writes only
when the count, `in_spot` or a position changes. The entity has
no `friendly_name` attribute.

### Protocol

Home Assistant calls these ESPHome actions on the node, as `esphome.<node>_bar_set_model` and so on
(`-` in the node name becomes `_`):

| Action | Variable | Content |
| --- | --- | --- |
| `bar_set_model` | `model` (JSON string) | Static content: language, texts, system components and room placements. Sent on `hello` and when it changes. A component with a HiFiSync drawing carries `drawing`: the HiFiSync SVG's HTTPS address with `?r=<drawingRevision>`, so a changed drawing gets a new address; the bar fetches it from HiFiSync itself. |
| `bar_set_values` | `values` (JSON string) | Live content: player, readings, listeners and the last played track. |
| `bar_set_settings` | `settings` (JSON string) | Volume, screen and dwell settings from the YAML above. Sent on `hello`. |
| `bar_set_screen` | `mode` | `on`, `dim` or `off`. |

The bar fires the event `esphome.bar_input` with `{bar, kind, target, value}`. Events whose `bar`
is not a configured `id` are ignored.

| `kind` | `target` | `value` | Effect |
| --- | --- | --- | --- |
| `hello` | none | none | The bar (re)started: HA sends model, settings, values and screen mode. |
| `tap` | `play`, `next`, `prev` | none | `media_player.media_play_pause`, `media_next_track`, `media_previous_track` on `player`. |
| `tap` | `page` | none | Page change on the bar; no call to the player. |
| `volume` | none | 0-100 | `media_player.volume_set`, limited by `ceiling` and `max_gesture`. |
| `wake` | none | none | Touch: the screen is on for `wake_s` seconds. |
| `screen` | `on`, `off` | none | The bar reports its own screen change; HA stops or resumes pushing values. |

### Limits

- The protocol caps the model at 32768 bytes; the bar refuses a larger one and keeps the previous one. HA cuts a larger model in this order: component labels, component
  drawings, components from the end, the room, the system. HA logs one warning naming what was dropped.
- HA sends `bar_set_values` at most twice per second; a change inside that window is sent once, with
  the latest state, when it ends. Unchanged values are not resent.
- The bar sends `volume` at most 5 times per second, with a trailing final value.
- An unavailable node does not stop the integration. Failed ESPHome actions are logged at debug
  level; failed `media_player` calls are logged as warnings.

### Screen states

The screen is `on` while the player is `playing`. Otherwise it is `dim` (to `dim_level`) while
someone is on the sofa, and for `off_hold_s` seconds after the last listener left. After that it
is `off`. Without `listeners`, an idle player turns the screen off at once. A touch on the bar
(`wake`) turns it on for `wake_s` seconds. While the screen is off HA sends no values and pushes the
current ones when it turns on again.

### Known limits in this version

- The listeners entity is not in the entity registry: it has no unique id, cannot be renamed or
  assigned to an area, and disappears from the state machine when the integration unloads.
- HiFiSync rasters (drawn component and room images) are not used; the bar shows the system and
  room as lists and positions.
