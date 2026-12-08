# Home Status Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Show current, local-model ventilation recommendations on request and learn from outcomes observed by Home Assistant.

**Architecture:** Add a versioned, opt-in status workflow alongside the silent study. HA owns status, feedback and saved evidence. Android shares the existing model and authenticated transport, then opens a native screen from controls or a voice intent.

**Tech Stack:** Home Assistant Python integration, Expo React Native and TypeScript, existing local Qwen runtime.

**Spec:** [Home status on Frame](../specs/2026-11-26-home-status-design.md)

## Global Constraints

One CO₂ scenario, a measured opening, optional upcoming mapped return, 15-minute follow-up/snooze, 30 outcomes retained up to 90 days. Keep all data local and the A/B/C comparison independent. Existing paired grants authorize app actions. Use fictional fixtures and installation-owned YAML.

## Review Focus

- A changed source or expired result cannot leave an actionable old suggestion. Task 1.
- Duplicate feedback cannot create multiple records. A click without sensor confirmation is insufficient. Task 1.
- Revocation and source-level permission checks cover write, model, and snapshot routes. Task 2.
- “Timer status” and device-specific questions must continue through existing speech routing. Task 3.
- A reconnect invalidates in-flight reads and removes active controls for the previous endpoint. Task 3.

## Tasks

### Task 1. HA recommendation and recorded outcomes

**Files:** `custom_components/domosenso_frame/home_status.py`, `tests/test_home_status.py`.

- [x] Write failing tests for a model suggestion, live invalidation, unsupported reasons, 15-minute feedback and reload, and a missing opening.
- [x] Implement `HomeStatus.observe`, `job`, `submit`, `feedback`, `snapshot` and `saved`, driven by an explicit clock and validated measurements.
- [x] Run `uv run --python 3.12 --with-requirements requirements-test.txt python -m pytest -q`.
- [x] Commit the HA status policy and tests.

### Task 2. HA integration

**Files:** Integration `co2_shadow_ha.py`, `home_status_ha.py`, `__init__.py` and `home-status-card.js`, `tests/co2_shadow_ha_smoke.py`, `docs/co2-shadow-study.md`.

- [x] Add a failing opt-in HA scenario that explicitly distinguishes an account with source read permission from a paired client allowed to submit analysis and feedback.
- [x] Expose profile `homeStatusVersion: 1` and register `home_status`, `home_status_job`, `home_status_result`, `home_status_feedback`, and read-only `home_status_snapshot`.
- [x] Connect freshness, calendar, storage and permission boundaries to the existing shadow runtime. Provide an optional Lovelace view using the status snapshot.
- [x] Verify on isolated HA 2026.9.2 and run HA integration and frontend suites.
- [x] Commit bridge, card and observer configuration instructions.

### Task 3. Native status and voice

**Files:** Android `App.tsx`, `src/ha/protocol.ts`, `src/voice/VoicePanel.tsx`, a focused `src/home-status` module, and native tests.

**Interfaces:** Follow [the HA v1 wire contract](../../co2-shadow-study.md#home-status-v1-wire-contract).

- [x] Write failing tests for status voice intent matching, wire validation, and the status model queue respecting the separate shadow job and voice priority.
- [x] Negotiate `homeStatusVersion: 1`. Open the native status screen from controls or the matched intent, poll while visible, and invalidate disconnected results. Localize screen and spoken copy. Process pending model jobs through the existing local voice runtime.
- [x] Run `npm test`, `npm run typecheck` and `npm run lint`. Exercise paired and unavailable screen states using fixtures.
- [x] Commit the Android changes and record any device acceptance limits.

## Verification

The HA implementation passed 517 Python tests, 31 frontend tests, and
independent HA 2026.9.2 protocol and persistence checks. The Android side passed
756 tests, type checking, strict lint, a verified Android JavaScript bundle, and
a development APK build. Acceptance of the foreground wake phrase, model output
and on-screen controls needs a paired Frame Pilot device and an enabled HA
endpoint. The same protocol can be enabled on an independent NAS-backed HA
endpoint.
