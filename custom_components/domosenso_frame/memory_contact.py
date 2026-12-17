"""Collect one signed 15 minute comparison, even without a connected screen."""

from dataclasses import dataclass, replace
from datetime import timedelta
import math
import time

from .memory_records import Observation, SourceRef, apply, resolve_source, retire
from .memory_runtime import Work


@dataclass(frozen=True)
class Report:
    role: str
    value: object
    at: int
    ref: SourceRef


class ContactTracker:
    def __init__(self, binding):
        self.binding = binding
        self.reset()

    def reset(self):
        self.edge = self.closed_at = self.latest = None
        self.confirmed = False
        self.reports = {}
        self.report_gap = False

    def finish(self, at, reason="", value=None):
        row = replace(
            self.edge,
            end=at,
            final=value,
            reason=reason,
            quality="incomplete" if reason else "complete",
        )
        self.edge = None
        self.confirmed = False
        return (row,)

    def advance(self, now_ms):
        if self.edge is None or now_ms < self.edge.start + 30000:
            return ()
        if self.edge.initial is None:
            return self.finish(now_ms, "baseline")
        if now_ms > self.edge.start + 1020000:
            return self.finish(now_ms, "timeout")
        if self.report_gap or not self.latest or now_ms - self.latest.at > 120000:
            return self.finish(now_ms, "gap")
        if not self.confirmed:
            self.confirmed = True
            return (self.edge,)
        return ()

    def feed(self, sample):
        at = sample.at
        # Distinct transitions can share a millisecond. Keep HA delivery order.
        previous = self.reports.get(sample.role)
        if previous and (at < previous.at or sample == previous):
            return ()
        self.reports[sample.role] = sample
        result = self.advance(at)
        if self.edge and sample.ref != self.edge.ref:
            return result + self.finish(at, "revision")
        if sample.role == "co2":
            if sample.value is None:
                self.latest = None
                return result + self.finish(at, "gap") if self.edge else result
            if self.edge and self.latest and at - self.latest.at > 120000:
                self.report_gap = True
            self.latest = sample
            if self.edge and at >= self.edge.start + 900000:
                return result + self.finish(at, value=sample.value)
        elif sample.value == self.binding.open:
            if self.closed_at is not None and at - self.closed_at >= 30000:
                fresh = self.latest and 0 <= at - self.latest.at <= 120000
                self.report_gap = False
                self.edge = Observation(
                    sample.ref, at, initial=self.latest.value if fresh else None
                )
            self.closed_at = None
        else:
            closed = sample.value == self.binding.closed
            if not closed:
                self.closed_at = None
            elif self.closed_at is None:
                self.closed_at = at
            if self.edge:
                if self.confirmed:
                    return result + self.finish(at, "closed" if closed else "unknown")
                self.edge = None
        return result


def identity(hass, binding):
    from homeassistant.helpers import entity_registry as er, device_registry as dr

    registry = er.async_get(hass)

    def token(entity):
        item = registry.async_get(entity)
        if item is None:
            return None
        device = (
            dr.async_get(hass).async_get(item.device_id) if item.device_id else None
        )
        return (
            item.id,
            item.device_id,
            item.area_id or getattr(device, "area_id", None),
        )

    pair = (token(binding.co2), token(binding.window))
    state = hass.states.get(binding.co2)
    if not all(pair) or (
        state
        and state.state not in ("unknown", "unavailable")
        and state.attributes.get("unit_of_measurement") != "ppm"
    ):
        return None
    return pair


async def attach(hass, runtime, binding):
    from homeassistant.core import callback
    from homeassistant.helpers.event import (
        async_track_state_change_event,
        async_track_state_report_event,
        async_track_time_interval,
    )

    tracker = ContactTracker(binding)
    ids = (binding.co2, binding.window)
    original = identity(hass, binding)
    if original is None:
        await runtime.executor(
            runtime.store.run,
            True,
            lambda db: retire(db, binding.key, int(time.time() * 1000)),
        )
        return
    ref = await runtime.executor(
        runtime.store.run,
        True,
        lambda db: resolve_source(db, binding, original, int(time.time() * 1000)),
    )
    runtime.refs[binding.key] = ref
    runtime.reset.append(tracker.reset)

    def emit(rows):
        for row in rows:
            op = Work(
                f"{binding.key}:{row.start}:{row.quality}",
                lambda db, item=row: apply(db, item),
            )
            if not runtime.offer(op):
                break

    @callback
    def tick(event=None):
        if runtime.closed or runtime.refs.get(binding.key) != ref:
            return
        now = int(time.time() * 1000)
        if not runtime.accepting:
            if event is not None or tracker.edge:
                runtime.gap()
            return
        if original != identity(hass, binding):
            runtime.refs.pop(binding.key, None)
            if tracker.edge:
                emit(tracker.finish(now, "revision"))
            runtime.offer(
                Work("retire:" + ref.scope(""), lambda db: retire(db, binding.key, now))
            )
            return
        if event is None:
            emit(tracker.advance(now))
            return
        entity = event.data["entity_id"]
        state = event.data.get("new_state", hass.states.get(entity))
        at = int(state.last_reported.timestamp() * 1000) if state else now
        value = state.state if state else None
        if entity == binding.co2:
            try:
                value = float(value)
                if (
                    not math.isfinite(value)
                    or not 0 <= value <= 100000
                    or state.attributes.get("unit_of_measurement") != "ppm"
                ):
                    value = None
            except (TypeError, ValueError):
                value = None
        emit(
            tracker.feed(
                Report("co2" if entity == binding.co2 else "contact", value, at, ref)
            )
        )

    @callback
    def timer(_now):
        tick()

    runtime.cancels.extend(
        (
            async_track_state_change_event(hass, list(ids), tick),
            async_track_state_report_event(hass, [binding.co2], tick),
            async_track_time_interval(hass, timer, timedelta(seconds=5)),
        )
    )
    for entity in ids:
        state = hass.states.get(entity)
        if state:
            from types import SimpleNamespace

            tick(SimpleNamespace(data={"entity_id": entity}))

    def reseed():
        from types import SimpleNamespace

        if runtime.refs.get(binding.key) != ref:
            return
        tick(SimpleNamespace(data={"entity_id": binding.co2}))
        state = hass.states.get(binding.window)
        if state and state.state == binding.closed:
            tracker.feed(
                Report("contact", binding.closed, int(time.time() * 1000), ref)
            )

    runtime.reseed.append(reseed)
    runtime.identities[binding.key] = original
