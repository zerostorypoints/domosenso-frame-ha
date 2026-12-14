# The home's assistant: a knowledge base in Home Assistant, a small model on the screen

Design record, 2026-12-14. Status: the direction agreed in conversation on 2026-12-10, written down
so it is not lost. Not a reviewed design and not a numbered spec. It lives here because the
knowledge base, the largest part not yet started, belongs to this repository; the model belongs to
domosenso-frame and the metadata to the catalog. It follows
[Home Status](2026-11-26-home-status-design.md), the assistant's one scenario today, and covers step 5 of
[Home notices](https://github.com/zerostorypoints/domosenso/blob/main/docs/superpowers/specs/2026-12-10-home-notices-design.md) ("outside the catalog: the Frame bridge as
producer and consumer; the knowledge base; the assistant") and names what step 4 has to deliver
first. Each part below says whether it is the maintainer's decision, a proposal he has not ruled
on, or a finding that was not verified.

## Intent

The maintainer's assessment of the assistant in the native Frame app: it is of no use, a plain
`if` would do the same. What he wants instead is an assistant of the home that speaks up on its
own with suggestions, understands that a device can change the climate of a room (his example: a
3D printer), and builds its own knowledge of what is in the home, who is there, and what could be
optimised or improved.

## What exists (read on 2026-12-10)

Read from `origin/main` of domosenso-frame (build 60) and domosenso-frame-ha (0.8.0).

- **Voice.** The on-device model (Qwen3 1.7B) only recognises the topic of a question;
  deterministic code composes the answer from the Home Assistant contracts. The documentation
  itself calls this "tested question variants".
- **Home Status agent.** One scenario: CO2, one window, the return time from the calendar. The
  model picks `show`, `wait` or `skip` and up to three reasons from a closed list of six. Home
  Assistant rejects anything outside the list and stores a `baselineDecision` beside it, the rule
  "window closed and ppm at or above the limit".
- **Speaking up.** None. The specification of 2026-11-26 excludes notifications outside a screen
  opened on request.
- **Memory.** Up to 30 ventilation outcomes from 90 days, CO2 only. The home profile is typed in
  by an administrator; the assistant writes nothing itself.
- **Plant audit, light advice, school reminders.** The same pattern: a choice from a list that
  Home Assistant prepared.

The model never sees the list of devices, so it cannot connect a printer to the temperature or the
dust of a room.

Not checked: how often the model's decision differs from the threshold rule. The data is in the
Agent mode tab of the app.

## Decisions of the maintainer

1. **Local only.** No data about the home goes to a cloud model. A hybrid with a cloud model
   behind the installation's consent was proposed and rejected.
2. **The hardware is the frame tablet.** The standalone tablet (8 GB RAM, Home Assistant on the
   same device) carries everything. No second machine for a larger model.
3. **The native app.** The model runs in Frame, not in Home Assistant.
4. **The starting knowledge comes from DomoSenso's metadata.** What a device does to its
   surroundings and what counteracts it is declared in the catalog, the layer that already says
   how components connect. The model's general knowledge is not the source.
5. **The knowledge base without training first** (approach A below), an adapter afterwards.
6. **One format for what the home tells its people**, shared by every screen. That became the
   notices contract and its hub ([Home notices](https://github.com/zerostorypoints/domosenso/blob/main/docs/superpowers/specs/2026-12-10-home-notices-design.md), SPEC-076 to
   SPEC-079, SPEC-083).

## Findings about the hardware and the runtime

- The model takes about 2.0 GB on the tablet and, since Frame build 57, loads only on request.
  The native service already lets it work with the screen off, so background work needs no new
  infrastructure.
- The installed QVAC SDK (0.23.0) has `finetune` (LoRA adapters), `decide` (questions with a
  typed answer), `embed` and `rag` (a local vector store). Frame uses none of them today.
- A 1.7B model on the tablet's CPU with a 2048-token context cannot reason about a whole home in
  one pass. Its tasks have to be small.

Not verified: whether `finetune` runs on the tablet; whether the SDK can delegate inference to
another device on the home network (remembered from QVAC's public documentation, not found in the
documentation of the installed version). The tablet must work alone in any case.

## Approaches

**A. A knowledge base in Home Assistant on the tablet, the model untrained (chosen).** Home
Assistant lists devices, rooms and presence, and computes relations from the Recorder ("the
printer draws 150 W, 20 minutes later PM2.5 in that room is 18 higher"). The model gets small
tasks: which candidate is worth showing, when, and in which words. Statistics confirm or reject a
hypothesis; confirmed facts and the household's reactions stay in the base.

**B. A plus a LoRA adapter trained off the tablet (later).** One adapter for all installations,
trained on the tasks of a home's assistant: a device type's likely effects, whether to interrupt,
the wording in Polish and English. Knowledge about one home stays in its base. Training needs
examples and a measure of quality; both come from the accepted and rejected suggestions of A.

**C. Training on the tablet, the home in the weights (rejected).** A fact in the weights cannot
be read, corrected or removed when the printer moves to another room, and feasibility on the
tablet is unverified.

## The three parts

**The catalog (`domosenso`)** declares, per step 4 of Home notices:

- for a kind of device: how to tell that it is running (power, a state), which quantity it
  changes, in which direction, after what delay, in what scope (the room);
- for a component or a kind: the levers, what lowers which quantity (a window lowers CO2 and
  dust, an awning lowers insolation).

The link between the two is the quantity ids the components already use. Today the catalog has
no effect, no lever and no `3d-printer` kind.

**Home Assistant on the tablet (`domosenso-frame-ha`)** builds the knowledge of the home:

- devices in rooms and their expected effects enter the base as hypotheses;
- the Recorder confirms each with the size and the delay measured in this home, or marks it
  "not observed here";
- presence patterns and the household's answers are added;
- everything is visible and editable in the home profile in Studio.

Finding rules in one home's data, the part a plain `if` cannot do, is the work of this base and is
deterministic, with the evidence stored.

**Frame (`domosenso-frame`)**: the model chooses among the candidate suggestions and words them.
It may also propose a kind for a device the catalog does not know, from its name and entities;
such a proposal is marked unconfirmed. That task is a candidate for the adapter.

The suggestion, the question and the household's answer travel as notices: classes `suggestion`
and `question`, `certainty` of `inferred` or `hypothesis`, the readings in `facts`, the responses
`useful`, `not_useful`, `wrong` and `mute` recorded by the hub as receipts. The bridge becomes one more
producer and consumer of the hub.

## How the assistant speaks (proposal, not ruled on)

Proposed on 2026-12-10. The maintainer answered by asking for the shared format first, so the
levels and numbers below are open.

Three levels, the quietest by default:

1. **A line on the screen**: one sentence in the existing Home Status line. Every suggestion.
2. **A card with buttons**: only when the radar sees someone at the frame, and only for a
   suggestion worth acting on within about a quarter of an hour.
3. **Voice**: off by default. When on, only for a short list of situations, for example air
   quality past its limit, still rising, and someone at home.

Three kinds of content:

- **Now**: "The printer has been running for 40 min. PM2.5 in the workshop went from 6 to 24."
- **Summary**: once a day at a fixed time, what it learned and what could be better ("CO2 in the
  bedroom passes the limit at about 2:30 on average. A window ajar kept it below on 4 of 5
  nights").
- **A question to the household**: at most one a day ("A device in the workshop draws 150 W for
  several hours. Is it a 3D printer?"). The answer goes into the base.

Limits:

- at most 3 cards a day; none at night or during a voice conversation, a timer alarm or music;
- "don't show" mutes the topic for 24 h; after three dismissals it is muted for good, which the
  home profile shows and can undo;
- "untrue" turns the fact back into a hypothesis;
- every suggestion shows the readings it came from;
- the assistant actuates nothing;
- a suggestion that needs someone present waits until someone is at home.

The numbers (3 cards, 24 h, three dismissals) are starting values, set in Studio. The notices
contract already carries the pieces: `attention` for the level, the hub's policy for quiet hours
and caps, `mute` for the topic.

A card as first sketched:

```
The printer has been running for 40 min. PM2.5 in the workshop went from 6 to 24.
At the last 3 prints an open window brought it down in 15 min.
[Useful]  [Don't show]  [Untrue]
```

## Order of work

1. **Catalog, step 4 of Home notices**: `activity`, `effects` and levers in the manifests and
   kinds, the `3d-printer` and `opening` kinds. Not started.
2. **Frame HA**: the knowledge base, confirmation from the Recorder, the home profile; the bridge
   as a producer and consumer of the hub. Not started.
3. **Frame**: choosing and showing suggestions, the household's reactions. Not started.
4. **The adapter**, once step 3 has collected reactions.

A trial was proposed before the design of steps 2 and 3 and has not been run: the untrained model
on the real device list of the tablet's Home Assistant. Its result shows which tasks need the
adapter.

Both installations of a home get the same components. A home whose Home Assistant runs on another
host with a native Frame is assessed in the same task, and a gap is recorded in that home's
rollout record.

## Open

- The way of speaking above, its levels and its numbers.
- Where the knowledge base is stored and its shape; how a relation is computed from the Recorder
  and what counts as confirmed.
- Which presence source the base uses and how a person is named in a suggestion.
- A device whose only trace is a smart plug: the base can ask the household what it is; how that
  answer becomes a kind.
- Whether the trial of the untrained model comes before or after step 1.
