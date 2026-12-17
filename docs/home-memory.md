# Window and CO₂ history

NG Air can display a window's current state from an existing single-contact
trend band. Enable Home Memory on the HA that owns the pair to add an
average of completed comparisons in the last 30 days. The window contact
and CO₂ sensor must be registered entities on that HA. The CO₂ source
must report ppm at least every two minutes.

Add the following block inside a Frame endpoint in YAML, or enter the
object under Home Memory in the integration options. Start with no readers.
Add the HA user IDs of authorized screens to reader_user_ids. Each reader
also needs read permission for both entities. Studio diagnostics and
observation details require an administrator. Reload the integration
after changing bindings. Keep the same key for the same physical pair.

```yaml
home_memory:
  enabled: true
  reader_user_ids: []
  sources:
    - key: room_air
      co2: sensor.example_co2
      window: binary_sensor.example_window
```

The default closed and open states are off and on. If the contact uses
different strings, set closed and open to match its existing NG rules.
The card asks the local HA WebSocket for domosenso_frame/home_memory_window
with version 1, co2 and window. It can still show current readings if this
command is absent or access is denied. No Android changes are needed.

A live change uses the last fresh sample at or before a confirmed chart
opening and the current reading. It can take time for Recorder to catch up.
The historical comparison uses a separate HA listener. After 30 seconds
closed and 30 seconds open, compare the initial value with the first report
15–17 minutes after opening. Include increases, decreases and unchanged
values. Ignore gaps, early closure and interrupted episodes. An open
contact cannot prove continuous ventilation. The mean describes observed
changes, without attributing cause. NG displays it after three samples.

Each HA keeps its own .domosenso_frame/home_memory_air.sqlite3 in the HA
configuration directory. One HA serves all its clients. A standalone HA
starts with independent history. No prior pilot data is imported. The
256 MiB database stores complete observations for 400 days, incomplete
ones for 30 days, diagnostics for seven days and 36 UTC monthly summaries.
A long shutdown delays expiry until at least one day of stable uptime.
The ordinary HA backup callbacks pause capture. Preserve the current file
when replacing a configuration if history matters. Restoring an older
configuration can rewind the observations. This is independent of Recorder.
Disable the option to stop capture and keep the file. Remove the option
before rolling back to a Bridge version that predates it.
