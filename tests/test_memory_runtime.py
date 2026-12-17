import asyncio
from test_controls import module
from memory_support import setup_store


def test_saturation_and_unload_have_no_silent_gaps(tmp_path):
    store, _, _, _ = setup_store(tmp_path)
    runtime = module("memory_runtime")

    async def exercise():
        rt = runtime.MemoryRuntime(store, asyncio.to_thread, {})
        await rt.start()

        def bump(db):
            db.execute("insert into diagnostics values (1,'ok')")

        for i in range(256):
            assert rt.offer(runtime.Work(str(i), bump))
        assert not rt.offer(runtime.Work("overflow", bump))
        assert rt.gaps == 1
        checkpoint = await rt.quiesce()
        assert not rt.accepting
        assert (
            store.run(
                False,
                lambda d: d.execute(
                    "select count(*) from diagnostics where code='ok'"
                ).fetchone()[0],
            )
            == 256
        )
        assert checkpoint.sequence >= 256
        await rt.async_resume()
        assert rt.accepting
        await rt.async_close()
        assert not rt.accepting and rt.worker.done()
        with store.exclusive():
            pass

    asyncio.run(exercise())
