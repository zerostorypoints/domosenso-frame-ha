# Guided ventilation pilot

When the selected CO₂ sensor reports a sustained rise above a configurable threshold,
Home Assistant makes one ventilation proposal available. The card explains what was
observed and lets a resident start a time-limited countdown, snooze the proposal, or
dismiss it for the current episode. The same Lovelace card works in Home Assistant and
in the Android Frame's **HA dashboard** view. The pilot uses a local Home Assistant rule.
See the [return-home shadow study](co2-shadow-study.md) to compare it with a
contextual rule and on-device Qwen using the same observations.

## Enable on an existing YAML endpoint

Choose an available Home Assistant CO₂ sensor with device class `carbon_dioxide` and
unit `ppm`. Use a core HA timer dedicated to the resident's countdown. Add the timer to
the endpoint's timers mapping and add `co2_proposal` to that endpoint. The following is
a fictional example. Keep your existing dashboard, data sources and timer mappings.

```yaml
domosenso_frame:
  endpoints:
    - id: frame
      name: Demo frame
      dashboard: /dashboard-demo/demo
      timers:
        writeEnabled: true
        items:
          - entity: timer.demo_ventilation
            label: Ventilation
            alarmDeviceId: null
      co2_proposal:
        sensor: sensor.demo_co2
        timer: timer.demo_ventilation
        label: Demo room
        threshold_ppm: 1000
        hold_seconds: 900
        max_age_seconds: 300
        duration_seconds: 600
        snooze_seconds: 600
```

`threshold_ppm` is an installation choice. The other values shown are defaults. Set
`max_age_seconds` to cover the normal reporting interval of the selected sensor.
Only one endpoint per Home Assistant installation can enable this pilot. Set up the
timer's alarm delivery separately if desired. [Shared timer setup](timers.md)

Restart HA after changing the YAML. Add `/domosenso_frame/co2-proposal-card.js` as a
JavaScript module resource and place this manual card where suggestions make sense,
such as the dashboard's ambient view.

```yaml
type: custom:domosenso-co2-proposal
endpoint: frame
```

Use the same dashboard and endpoint for both clients. Placement and dashboard
visibility control when the card can be seen. The card itself does not wake the
tablet or navigate. Remove the card and endpoint rule to disable the pilot.

## Decisions and observations

- The rule requires multiple fresh above-threshold reports and restarts the dwell
  after a reading gap, invalid data or a reading at or below the threshold.
- A Home Assistant account needs READ access to the sensor and timer. Shared
  decisions require timer CONTROL and a write-enabled timer mapping. The classic
  dashboard uses its authenticated HA user. Native pairing still governs the separate
  native timer commands. The server chooses the preconfigured helper and duration,
  rechecks the observation before dispatch and refuses to replace an active countdown.
- A countdown starts only on a resident's choice. Repeated confirmations of the
  same proposal consult the same action. Competing clients cannot start it twice.
  Snoozing a suggestion issues a fresh decision when it becomes visible again.
- The card attributes the result to a new CO₂ report after the selected countdown
  was observed to finish. Cancellation has its own status. A replaced timer or
  insufficient evidence leaves the outcome unverified. The UI shows before/after
  readings without inferring that someone opened a window.
- Proposals, snoozes and follow-up observations are in memory. After Home Assistant
  restarts, the rule collects fresh evidence and old proposal IDs are invalid.
  The timer and its durable dispatch receipts use the existing HA/Frame timer
  behavior.

## Verify on an independent HA

With the Home Assistant 2026.9.2 container image installed, run from the repository
root. The smoke test starts fresh HA with fictional data, checks normal and read-only
users over WebSocket, submits two concurrent confirmations, and measures the result
after an actual HA helper timer finishes.

```sh
docker run --rm --entrypoint python -v "$PWD:/src:ro" \
  ghcr.io/home-assistant/home-assistant:2026.9.2 /src/tests/co2_proposal_ha_smoke.py
```

Use `npm test` for the card test suite. Check the chosen dashboard in the browser and
Frame after configuring a real installation, including dismissal, sensor outage,
and reconnection with an open proposal.
