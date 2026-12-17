import asyncio
from types import SimpleNamespace
import pytest
from memory_support import setup_store
from test_controls import module


def test_backup_pauses_and_resumes(tmp_path):
    store, _, _, _ = setup_store(tmp_path)
    api = module("backup")
    m = module("memory_runtime")

    async def exercise():
        rt = m.MemoryRuntime(store, asyncio.to_thread, {})
        await rt.start()
        hass = SimpleNamespace(data={"domosenso_frame": {"memory": rt}})
        await api.async_pre_backup(hass)
        assert not rt.offer(m.Work("x", lambda db: None))
        await api.async_post_backup(hass)
        assert rt.accepting and rt.gaps == 1
        await rt.async_close()

    asyncio.run(exercise())


def test_paused_gap_is_durable_before_next_opening(tmp_path):
    store, r, _, ref = setup_store(tmp_path)
    api = module("backup")
    m = module("memory_runtime")

    async def exercise():
        rt = m.MemoryRuntime(store, asyncio.to_thread, {})
        await rt.start()
        hass = SimpleNamespace(data={"domosenso_frame": {"memory": rt}})
        await api.async_pre_backup(hass)
        rt.gap()
        await api.async_post_backup(hass)
        assert rt.unreported == 0
        assert (
            store.run(
                False,
                lambda db: db.execute("select count(*) from diagnostics").fetchone()[0],
            )
            == 1
        )
        assert rt.offer(
            m.Work("opening", lambda db: r.apply(db, r.Observation(ref, 1000)))
        )
        await rt.queue.join()
        assert (
            store.run(
                False,
                lambda db: db.execute("select quality from observations").fetchone()[0],
            )
            == "pending"
        )
        await rt.async_close()

    asyncio.run(exercise())


def test_backup_blocks_replacement_runtime(tmp_path):
    api = module("backup")
    m = module("memory_runtime")
    store, _, _, _ = setup_store(tmp_path)

    async def exercise():
        rt = m.MemoryRuntime(store, asyncio.to_thread, {})
        await rt.start()
        state = {
            "memory": rt,
            "endpoints": {
                "hall": {
                    "id": "hall",
                    "home_memory": {
                        "enabled": True,
                        "sources": [
                            {"key": "a", "co2": "sensor.c", "window": "binary_sensor.w"}
                        ],
                    },
                }
            },
        }
        hass = SimpleNamespace(data={"domosenso_frame": state})
        await api.async_pre_backup(hass)
        await rt.async_close()
        del state["memory"]
        with pytest.raises(ValueError, match="backup"):
            await m.async_setup(hass, state)
        await api.async_post_backup(hass)

    asyncio.run(exercise())


def test_backup_skips_suspended_storage_and_clears_failed_guard(tmp_path):
    api = module("backup")
    m = module("memory_runtime")
    store, _, _, _ = setup_store(tmp_path)

    async def exercise():
        rt = m.MemoryRuntime(store, asyncio.to_thread, {})
        hass = SimpleNamespace(data={"domosenso_frame": {"memory": rt}})
        rt.state = "foreign"
        await api.async_pre_backup(hass)
        await api.async_post_backup(hass)
        assert not rt.paused
        rt.state = "ready"

        async def fail():
            rt.paused = True
            raise TimeoutError()

        rt.quiesce = fail
        with pytest.raises(TimeoutError):
            await api.async_pre_backup(hass)
        assert not hass.data.get("domosenso_frame_memory_backup")
        assert not rt.paused

    asyncio.run(exercise())
