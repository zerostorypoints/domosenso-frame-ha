import asyncio
import time

import pytest
from test_controls import module
from test_timer_api import Connection
from memory_support import setup_store


def test_revoke_during_await_hides_even_metadata(tmp_path):
    store, r, b, ref = setup_store(tmp_path)
    api = module("memory_api")
    runtime = module("memory_runtime")
    policy = module("memory_config").EndpointPolicy(True, ("fictional-user",), (b,))
    c = Connection()
    c.user.is_admin = False
    now = int(time.time() * 1000)
    store.run(
        True,
        lambda db: r.apply(
            db, r.Observation(ref, now - 900000, now, 1250, 810, "complete")
        ),
    )

    async def exercise():
        rt = runtime.MemoryRuntime(store, asyncio.to_thread, {"hall": policy})
        rt.refs[b.key] = ref
        await rt.start()
        server = api.Reader(rt, lambda _: True)
        msg = dict(endpoint="hall", source=b.key)
        result = await server.request(c, msg, "snapshot")
        assert result["latest"]["delta"] == -440
        assert set(result) == {
            "version",
            "state",
            "asOfUtc",
            "latest",
            "month",
            "limitations",
        }
        with pytest.raises(ValueError):
            await server.request(c, msg, "health")
        c.user.is_admin = True
        evidence = await server.request(c, msg, "evidence")
        assert evidence["rows"][0]["delta"] == -440
        c.user.is_admin = False
        original = rt.read

        async def revoke(op):
            data = await original(op)
            c.user.permissions.check_entity = lambda entity, _: entity != b.window
            return data

        rt.read = revoke
        with pytest.raises(ValueError):
            await server.request(c, msg, "snapshot")
        c.user.permissions.check_entity = lambda *_: True
        c.user.id = "recreated"
        with pytest.raises(ValueError):
            await server.request(c, msg, "snapshot")
        await rt.async_close()

    asyncio.run(exercise())


@pytest.mark.parametrize("revoked", ["user", "token"])
def test_session_revalidated_before_delivery(tmp_path, revoked):
    from types import SimpleNamespace

    store, _, b, ref = setup_store(tmp_path)
    api = module("memory_api")
    m = module("memory_runtime")
    c = Connection()
    c.user.is_admin = True
    c.refresh_token_id = "valid"
    policy = module("memory_config").EndpointPolicy(True, (), (b,))

    async def exercise():
        rt = m.MemoryRuntime(store, asyncio.to_thread, {"hall": policy})
        await rt.start()
        rt.refs[b.key] = ref
        rt.import_report = {"eligible": 999}
        reader = api.Reader(rt, lambda _: True)
        active = True

        async def get_user(uid):
            return c.user if active or revoked != "user" else None

        reader.auth = SimpleNamespace(
            async_get_user=get_user,
            async_get_refresh_token=lambda _: (
                SimpleNamespace(user=c.user) if active or revoked != "token" else None
            ),
        )
        try:
            health = await reader.request(c, {"endpoint": "hall"}, "health")
            original = rt.read

            async def revoke(op):
                nonlocal active
                data = await original(op)
                active = False
                return data

            rt.read = revoke
            with pytest.raises(ValueError):
                await reader.request(
                    c, {"endpoint": "hall", "source": b.key}, "snapshot"
                )
            assert not health.get("imports")
        finally:
            await rt.async_close()

    asyncio.run(exercise())


def test_window_summary_exact_pair_and_last_thirty_days(tmp_path):
    store, r, b, ref = setup_store(tmp_path)
    api = module("memory_api")
    runtime = module("memory_runtime")
    policy = module("memory_config").EndpointPolicy(True, ("fictional-user",), (b,))
    c = Connection()
    c.user.is_admin = False
    now = int(time.time() * 1000)

    def seed(db):
        for age, final in [(1, 820), (2, 1000), (3, 1030), (31, 1700)]:
            end = now - age * 86400000
            r.apply(db, r.Observation(ref, end - 900000, end, 1000, final, "complete"))
        r.apply(
            db, r.Observation(ref, now - 1000, now, quality="incomplete", reason="gap")
        )

    store.run(True, seed)

    async def exercise():
        rt = runtime.MemoryRuntime(store, asyncio.to_thread, {"hall": policy})
        rt.refs[b.key] = ref
        await rt.start()
        server = api.Reader(rt, lambda _: True)
        msg = dict(co2=b.co2, window=b.window)
        try:
            result = await server.window(c, msg)
            assert result == dict(count=3, mean=-50)
            for other in (dict(window="binary_sensor.other"), dict(co2="sensor.other")):
                with pytest.raises(ValueError):
                    await server.window(c, msg | other)
            original = rt.read

            async def revoke(query):
                data = await original(query)
                c.user.permissions.check_entity = lambda *_: False
                return data

            rt.read = revoke
            with pytest.raises(ValueError):
                await server.window(c, msg)
        finally:
            await rt.async_close()

    asyncio.run(exercise())
