# Home status on Frame

Residents can open a dedicated Home status screen from Frame Controls or ask
“Hey Domo, tell me the status” or “Hey Domo, podaj status” using the existing
foreground wake feature. The spoken response summarizes the screen. The first
scenario covers a CO₂ measurement, its configured ventilation opening, and a
planned return from the mapped calendar.

## Approaches

Generating only on demand avoids background inference and adds model latency
to opening the screen. Preparing an analysis when meaningful input changes
lets the screen open promptly and gives HA a current result to share. Use the
second approach with immediate refresh when opened. Voice and the existing
shadow study keep priority over background status analysis. The screen also
shows current measurements while an analysis is pending or unavailable.

## Behavior

HA owns current readings, freshness, calendar selection, and any stored
recommendation. Frame runs Qwen locally on a snapshot with bounded numeric
context. Qwen chooses whether to suggest ventilation, wait, or skip, cites
supported reasons, and may propose remembering the outcome. HA checks the
job against current facts before accepting the result. An open or unknown
window, missing data, a moved calendar event, and expired or superseded jobs
are independently checked. Frame uses localized text based on validated
reasons. The recommendation can disappear on the next screen refresh when
the window opens, with the latest facts still visible.

Residents can mark a ventilation attempt or defer the suggestion for 15
minutes. HA stores an outcome only when it can independently observe an
opening and fresh CO₂ samples around the attempt and at follow-up. It keeps
up to 30 outcomes for 90 days, scoped to the configured sources. A subsequent
analysis receives only a recent comparable observation. A stored CO₂ change
describes an observation, not an estimated causal effect.

Status is opt-in per installation, uses the existing paired grant for app
operations, and never operates a window. The Home Assistant view uses the
same fresh read model with read permission on all mapped sources. Existing
shadow-study job, eligibility, and scoring behavior remains independent.
Notifications outside the on-demand screen, energy recommendations and a new
always-listening keyword are outside this version.
