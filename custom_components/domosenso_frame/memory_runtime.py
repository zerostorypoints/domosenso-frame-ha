"""A single serialized writer. No HA objects enter SQLite work items."""

import asyncio
from dataclasses import dataclass
import logging
from pathlib import Path
import sqlite3
import time
from typing import Callable

from .memory_config import normalize
from .memory_store import Store

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Work:
    key: str
    operation: Callable


def interrupt(db):
    db.execute("""UPDATE observations SET quality='incomplete',reason='interrupted',
               end=start WHERE quality='pending'""")


class MemoryRuntime:
    def __init__(self, store, executor, policies):
        self.store, self.executor, self.policies = store, executor, policies
        self.refs = {}
        self.identities = {}
        self.cancels = []
        self.pending = set()
        self.queue = asyncio.Queue(256)
        self.worker = self.lock = None
        self.closed = self.paused = False
        self.gaps = self.unreported = 0
        self.state = "starting"
        self.reset = []
        self.reseed = []
        self.wall_origin = time.time() - time.monotonic()
        self.started = time.monotonic()
        self.maintenance_lock = asyncio.Lock()

    @property
    def accepting(self):
        return (
            not self.closed
            and not self.paused
            and not self.unreported
            and self.state == "ready"
        )

    async def start(self):
        guard = self.store.exclusive()
        await self.executor(guard.__enter__)
        self.lock = guard
        health = await self.executor(self.store.open)
        self.state = health.state
        if self.state == "ready":
            await self.executor(self.store.run, True, interrupt)
            self.worker = asyncio.create_task(self._write_loop(), name="Frame memory")

    def gap(self):
        self.gaps += 1
        self.unreported += 1
        if self.unreported > 1:
            return
        for reset in self.reset:
            reset()

    def offer(self, item):
        if not self.accepting:
            if not self.closed:
                self.gap()
            return False
        if item.key in self.pending:
            return True
        if self.queue.full():
            self.gap()
            return False
        self.pending.add(item.key)
        self.queue.put_nowait(item)
        return True

    async def read(self, op):
        if not self.accepting:
            raise ValueError("Memory unavailable")
        result = await self.executor(self.store.run, False, op)
        if not self.accepting:
            raise ValueError("Memory unavailable")
        return result

    async def maintenance(self):
        from .memory_retention import maintain

        try:
            await maintain(self)
        except (OSError, sqlite3.DatabaseError, ValueError):
            self.state = "maintenance_error"

    async def _write(self, op):
        for delay in (0, 0.05, 0.15, 0.45):
            if delay:
                await asyncio.sleep(delay)
            try:
                await self.executor(self.store.run, True, op)
                return
            except sqlite3.OperationalError as exc:
                if (
                    getattr(exc, "sqlite_errorcode", None)
                    not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                    or delay == 0.45
                ):
                    raise

    async def _write_loop(self):
        while True:
            item = await self.queue.get()
            try:
                if item is None:
                    return
                if self.state != "ready":
                    self.gap()
                    continue
                async with self.maintenance_lock:
                    await self._write(item.operation)
            except (sqlite3.DatabaseError, OSError) as exc:
                self.state = "storage_error"
                self.gap()
                _LOG.error("Home Memory suspended (%s)", type(exc).__name__)
            except Exception as exc:
                self.gap()
                _LOG.warning("Home Memory skipped work (%s)", type(exc).__name__)
            finally:
                if item is not None:
                    self.pending.discard(item.key)
                try:
                    if (
                        self.state == "ready"
                        and self.unreported
                        and self.queue.empty()
                        and not self.paused
                    ):
                        async with self.maintenance_lock:
                            await self._flush_gap()
                            if not self.closed and not self.paused:
                                self._seed()
                except (OSError, sqlite3.Error, ValueError):
                    self.state = "storage_error"
                finally:
                    self.queue.task_done()

    async def _flush_gap(self):
        if not self.unreported:
            return
        count = self.unreported

        def record_gap(db):
            interrupt(db)
            db.execute(
                "INSERT INTO diagnostics VALUES (?,?)",
                (int(time.time() * 1000), "gap:" + str(count)),
            )

        await self._write(record_gap)
        # All reports up to this point belong to the same interrupted interval.
        self.unreported = 0

    def _seed(self):
        for reseed in self.reseed:
            reseed()

    async def quiesce(self):
        if self.closed or self.paused or self.state != "ready":
            raise ValueError("Already paused or unavailable")
        self.paused = True
        await asyncio.wait_for(self.queue.join(), 5)
        if self.state != "ready":
            raise ValueError("Storage failure")
        async with self.maintenance_lock:
            return await self.executor(self.store.health)

    async def async_resume(self):
        async with self.maintenance_lock:
            if self.closed or not self.paused:
                return
            if not self.unreported:
                self.gap()
            await self._flush_gap()
            self.paused = False
            self._seed()

    async def _drain(self):
        if self.worker:
            await self.queue.put(None)
            await self.worker
        async with self.maintenance_lock:
            if self.lock:
                await self.executor(self.lock.__exit__, None, None, None)
            self.lock = None

    async def async_close(self):
        if self.closed:
            return
        self.closed = True
        for cancel in self.cancels:
            cancel()
        self.drain = asyncio.create_task(self._drain())
        try:
            await asyncio.wait_for(asyncio.shield(self.drain), 5)
        except TimeoutError:
            _LOG.warning("Home Memory shutdown draining under exclusive lock")


async def async_setup(hass, state):
    if hass.data.get("domosenso_frame_memory_backup"):
        raise ValueError("Reload memory after backup")
    policies = normalize(state["endpoints"].values())
    if not any(p.enabled for p in policies.values()):
        return None
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP

    store = Store(Path(hass.config.path()), state["saved"]["installationId"])
    runtime = MemoryRuntime(store, hass.async_add_executor_job, policies)
    state["memory"] = runtime

    async def stop(_):
        await runtime.async_close()

    try:
        await runtime.start()
        if runtime.accepting:
            from .memory_contact import attach

            bindings = {
                b.key: b for policy in policies.values() for b in policy.sources
            }
            for binding in bindings.values():
                await attach(hass, runtime, binding)
            from .memory_retention import schedule

            schedule(hass, runtime)
        # async_close removes this subscription on both stop and unload.
        runtime.cancels.append(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, stop))
        return runtime
    except BaseException:
        await runtime.async_close()
        raise
