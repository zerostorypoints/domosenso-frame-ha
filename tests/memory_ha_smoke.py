"""Exercise real HA sessions over loopback, with no Recorder, APK or model."""

import asyncio
import logging
from dataclasses import replace
from pathlib import Path
import shutil
import tempfile
import time


def ready(report):
    return all(report.get(k) is True for k in ("web", "identity", "offline")) and (
        type(report.get("expected")) is int
        and report.get("restored") == report["expected"]
        and report.get("after_write") == report["expected"] + 1
    )


async def main():
    from aiohttp import ClientSession
    from homeassistant import loader, bootstrap
    from homeassistant.core import HomeAssistant

    domain = "domosenso_frame"
    co2, window = "sensor.demo_co2", "binary_sensor.window"
    with tempfile.TemporaryDirectory() as root:
        shutil.copytree(
            Path(__file__).resolve().parents[1] / "custom_components",
            Path(root) / "custom_components",
        )
        hass = HomeAssistant(root)
        loader.async_setup(hass)
        hass.config.skip_pip = True
        endpoint = dict(
            id="hall",
            name="Fictional",
            dashboard="/dashboard-room/main",
            home_memory=dict(
                enabled=True, sources=[dict(key="air", co2=co2, window=window)]
            ),
        )
        config = {
            "http": {"server_host": "127.0.0.1", "server_port": 18189},
            domain: {"endpoints": [endpoint]},
        }
        try:
            assert await bootstrap.async_from_config_dict(config, hass)
            await hass.async_start()
            await hass.async_block_till_done()
            rt = hass.data[domain]["memory"]
            assert rt.accepting
            from custom_components.domosenso_frame.config_flow import FrameOptionsFlow
            from types import SimpleNamespace

            form = SimpleNamespace(
                hass=SimpleNamespace(data={}, states=hass.states),
                config_entry=SimpleNamespace(
                    options={
                        "photo_albums_enabled": True,
                        "photo_albums_entity": "sensor.album",
                        "photo_albums_script": "script.album",
                    },
                    data={"endpoint": endpoint},
                ),
                async_create_entry=lambda **kw: kw,
                async_show_form=lambda **kw: kw,
                add_suggested_values_to_schema=lambda schema, values: schema,
            )
            first = await FrameOptionsFlow.async_step_init(form)
            saved = await FrameOptionsFlow.async_step_init(
                form, first["data_schema"]({"home_memory": endpoint["home_memory"]})
            )
            assert saved["data"]["photo_albums_enabled"] is True, saved
            form.config_entry.options = saved["data"]
            disabled = await FrameOptionsFlow.async_step_init(
                form, first["data_schema"]({"photo_albums_enabled": False})
            )
            assert disabled["data"]["home_memory"] == endpoint["home_memory"]
            assert disabled["data"]["photo_albums_enabled"] is False
            from homeassistant.helpers import entity_registry
            from custom_components.domosenso_frame.memory_contact import attach

            assert "air" not in rt.refs, "unknown registry identity must suspend"
            registry = entity_registry.async_get(hass)
            for entity in (co2, window):
                kind, name = entity.split(".")
                item = registry.async_get_or_create(
                    kind, "demo", name, suggested_object_id=name
                )
                assert item.entity_id == entity
            await attach(hass, rt, rt.policies["hall"].sources[0])
            admin = await hass.auth.async_create_user(
                "Operator", group_ids=["system-admin"]
            )
            reader = await hass.auth.async_create_user(
                "Display", group_ids=["system-users"]
            )
            assert admin.is_admin and not reader.is_admin
            async with ClientSession() as client:

                async def request(user, kind, **kw):
                    token = await hass.auth.async_create_refresh_token(
                        user, client_id="http://localhost/"
                    )
                    async with client.ws_connect(
                        "http://127.0.0.1:18189/api/websocket"
                    ) as ws:
                        assert (await ws.receive_json(timeout=5))[
                            "type"
                        ] == "auth_required"
                        await ws.send_json(
                            dict(
                                type="auth",
                                access_token=hass.auth.async_create_access_token(token),
                            )
                        )
                        assert (await ws.receive_json(timeout=5))["type"] == "auth_ok"
                        await ws.send_json(
                            dict(
                                type=domain + "/home_memory_" + kind,
                                id=1,
                                version=1,
                                **({} if kind == "window" else {"endpoint": "hall"}),
                                **kw,
                            )
                        )
                        return await ws.receive_json(timeout=5)

                assert not (await request(reader, "snapshot", source="air"))["success"]
                rt.policies["hall"] = replace(
                    rt.policies["hall"], reader_user_ids=(reader.id,)
                )
                empty = await request(reader, "snapshot", source="air")
                assert empty["result"]["state"] == "empty", empty
                edge = time.time() - 901

                async def report(entity, value, t):
                    hass.states.async_set(
                        entity,
                        value,
                        {"unit_of_measurement": "ppm"} if entity == co2 else {},
                        timestamp=edge + t,
                    )
                    await hass.async_block_till_done()

                await report(window, "off", -50)
                await report(co2, "1250", -5)
                await report(window, "on", 0)
                for s in range(60, 900, 60):
                    await report(co2, "1100", s)
                await report(co2, "810", 900)
                await rt.queue.join()
                for user in (reader, admin):
                    result = await request(user, "snapshot", source="air")
                    assert result["result"]["latest"]["delta"] == -440, result
                    assert result["result"]["month"]["count"] == 1
                assert (await request(reader, "window", co2=co2, window=window))[
                    "result"
                ] == {"count": 1, "mean": -440}
                assert not (
                    await request(
                        reader, "window", co2=co2, window="binary_sensor.elsewhere"
                    )
                )["success"]
                assert not (await request(reader, "health"))["success"]
                health = await request(admin, "health")
                assert health["result"]["sources"][0]["count"] == 1
                assert (await request(admin, "evidence", source="air"))["result"][
                    "rows"
                ][0]["quality"] == "complete"
                from custom_components.domosenso_frame import backup

                await backup.async_pre_backup(hass)
                await report(window, "off", 901)
                await backup.async_post_backup(hass)
                assert rt.unreported == 0 and rt.accepting and rt.reseed
                hass.states.async_set(co2, "0.04", {"unit_of_measurement": "%"})
                await hass.async_block_till_done()
                await rt.queue.join()
                assert "air" not in rt.refs
                assert not (await request(reader, "snapshot", source="air"))["success"]
                await report(co2, "815", 902)
                await attach(hass, rt, rt.policies["hall"].sources[0])
                assert rt.refs["air"].revision == 2
                assert (await request(reader, "snapshot", source="air"))["result"][
                    "state"
                ] == "empty"
                from custom_components.domosenso_frame.memory_runtime import async_setup

                await rt.async_close()
                assert (
                    await async_setup(hass, {"endpoints": {"hall": {"id": "hall"}}})
                    is None
                )
                restarted = await async_setup(hass, hass.data[domain])
                assert restarted.accepting and restarted.refs["air"].revision == 2
                await restarted.queue.join()
                assert (
                    await restarted.read(
                        lambda db: db.execute(
                            "select count(*) from observations"
                        ).fetchone()[0]
                    )
                    == 1
                )
                print(
                    "PASS HA scoped browser read, 1 observation without clients, admin evidence"
                )
        except BaseException:
            import traceback

            traceback.print_exc()
            raise
        finally:
            errors = []

            class Capture(logging.Handler):
                def emit(self, record):
                    errors.append(record.getMessage())

            logger = logging.getLogger("homeassistant.core")
            capture = Capture(logging.ERROR)
            logger.addHandler(capture)
            try:
                await hass.async_stop(force=True)
            finally:
                logger.removeHandler(capture)
            assert not any(
                "unknown job listener" in error and "memory_runtime" in error
                for error in errors
            ), errors


if __name__ == "__main__":
    asyncio.run(main())
