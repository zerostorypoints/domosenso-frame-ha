"""__init__ wiring of the bar runtimes with a fake hass (homeassistant itself is stubbed)."""
import asyncio
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

PREFIXES = ('homeassistant', 'cryptography')


class StubFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Serves MagicMock modules for the third-party packages the venv lacks."""
    def find_spec(self, name, path, target=None):
        if name.split('.')[0] in PREFIXES:
            return importlib.machinery.ModuleSpec(name, self, is_package=True)

    def create_module(self, spec):
        mod = MagicMock(__path__=[], __name__=spec.name, __spec__=spec)
        return mod

    def exec_module(self, module):
        pass


def load():
    finder = StubFinder()
    before = set(sys.modules)
    sys.meta_path.insert(0, finder)
    try:
        import homeassistant.core
        homeassistant.core.callback = lambda fn: fn
        root = Path(__file__).parents[1] / 'custom_components/domosenso_frame'
        spec = importlib.util.spec_from_file_location(
            'bar_wiring_package', root / '__init__.py', submodule_search_locations=[str(root)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.meta_path.remove(finder)
        for name in set(sys.modules) - before:
            if name.split('.')[0] in PREFIXES or name.startswith('bar_wiring_package'):
                sys.modules.pop(name, None)


class Bus:
    def __init__(self):
        self.handlers = []

    def async_listen(self, name, fn):
        entry = (name, fn)
        self.handlers.append(entry)
        return lambda: self.handlers.remove(entry)

    def fire(self, name, data):
        for n, fn in list(self.handlers):
            if n == name:
                fn(SimpleNamespace(data=data))


def test_bars_started_dispatch_and_cleanup():
    init = load()
    calls, timers, tasks = [], [], []
    states = {}
    async def async_call(d, s, data, blocking=False):
        calls.append((d, s, data))

    hass = SimpleNamespace(
        bus=Bus(), states=SimpleNamespace(get=states.get), config=SimpleNamespace(language='de'),
        data={init.DOMAIN: None},
        services=SimpleNamespace(async_call=async_call),
        async_create_task=tasks.append)
    state = {}
    hass.data[init.DOMAIN] = state
    bar = {'id': 'living', 'node': 'bar-node', 'player': 'media_player.living_room',
           'volume': {'ceiling': 60, 'max_gesture': 10, 'step': 1}, 'screen': {'dim_level': 20, 'wake_s': 30, 'off_hold_s': 120},
           'dwell': {'component_s': 3, 'overview_s': 4}}
    init._start_bars(hass, state, [bar], lambda delay, fn: (timers.append(fn), lambda: timers.remove(fn))[1])
    assert state['bars_close'] and timers
    hass.bus.fire('esphome.bar_input', {'bar': 'living', 'kind': 'tap', 'target': 'play', 'value': None})
    assert len(tasks) == 1
    asyncio.run(tasks[0])
    assert calls == [('media_player', 'media_play_pause', {'entity_id': 'media_player.living_room'})]
    hass.bus.fire('esphome.bar_input', {'bar': 'other', 'kind': 'tap', 'target': 'play', 'value': None})
    assert len(calls) == 1
    state['bars_close']()
    assert hass.bus.handlers == [] and timers == []


def test_no_bars_starts_nothing():
    init = load()
    state = {}
    init._start_bars(SimpleNamespace(), state, [], None)
    assert 'bars_close' not in state

