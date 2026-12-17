"""Callbacks for HA's own backup platform. An absent post hook leaves capture paused."""


async def async_pre_backup(hass):
    if hass.data.get("domosenso_frame_memory_backup"):
        raise ValueError("Backup already active")
    hass.data["domosenso_frame_memory_backup"] = True
    runtime = hass.data.get("domosenso_frame", {}).get("memory")
    if runtime and not runtime.closed:
        await runtime.quiesce()


async def async_post_backup(hass):
    runtime = hass.data.get("domosenso_frame", {}).get("memory")
    if not hass.data.pop("domosenso_frame_memory_backup", False):
        return
    if runtime and not runtime.closed:
        await runtime.async_resume()
