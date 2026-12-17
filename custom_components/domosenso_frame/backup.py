"""Callbacks for HA's own backup platform. An absent post hook leaves capture paused."""


async def async_pre_backup(hass):
    if hass.data.get("domosenso_frame_memory_backup"):
        raise ValueError("Backup already active")
    hass.data["domosenso_frame_memory_backup"] = True
    runtime = hass.data.get("domosenso_frame", {}).get("memory")
    if not runtime or runtime.closed or runtime.state != "ready":
        return
    try:
        await runtime.quiesce()
    except BaseException:
        hass.data.pop("domosenso_frame_memory_backup", None)
        if runtime.paused and not runtime.closed and runtime.state == "ready":
            await runtime.async_resume()
        raise


async def async_post_backup(hass):
    runtime = hass.data.get("domosenso_frame", {}).get("memory")
    if not hass.data.pop("domosenso_frame_memory_backup", False):
        return
    if runtime and not runtime.closed:
        await runtime.async_resume()
