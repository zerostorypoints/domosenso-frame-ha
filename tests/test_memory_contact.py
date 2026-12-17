import pytest
from memory_support import setup_store
from test_controls import module


@pytest.mark.parametrize("final,delta", [(810, -440), (1250, 0), (1251, 1)])
def test_open_edge_and_fresh_repeated_report_without_browser(tmp_path, final, delta):
    _, _, binding, ref = setup_store(tmp_path)
    m = module("memory_contact")
    t = m.ContactTracker(binding)

    def feed(role, value, at):
        return t.feed(m.Report(role, value, at, ref))

    assert not feed("contact", "on", 1)
    feed("contact", "off", 20000)
    feed("co2", 1250, 30000)
    assert not feed("contact", "on", 50000)
    assert not t.advance(79999)
    assert t.advance(80000)[0].start == 50000
    assert not feed("contact", "on", 81000)
    for at in range(150000, 950000, 100000):
        assert not feed("co2", 1000, at)
    (result,) = feed("co2", final, 950000)
    assert result.delta == delta
    assert not feed("co2", final, 950000)


def test_chatter_and_gap(tmp_path):
    _, _, binding, ref = setup_store(tmp_path)
    m = module("memory_contact")
    t = m.ContactTracker(binding)
    for at, v in [(0, "off"), (30000, "on"), (59999, "off")]:
        assert not t.feed(m.Report("contact", v, at, ref))
    t.feed(m.Report("co2", 910, 60000, ref))
    t.feed(m.Report("contact", "on", 90000, ref))
    assert t.advance(120000)[0].quality == "pending"
    assert not t.advance(180000)
    assert t.advance(180001)[0].reason == "gap"


def test_gap_during_confirmation_cannot_be_hidden_by_next_report(tmp_path):
    _, _, binding, ref = setup_store(tmp_path)
    m = module("memory_contact")
    t = m.ContactTracker(binding)
    outputs = []
    for role, value, at in [
        ("co2", 900, 0),
        ("contact", "off", 15000),
        ("contact", "on", 115000),
        ("co2", 880, 130000),
    ]:
        outputs.extend(t.feed(m.Report(role, value, at, ref)))
    outputs.extend(t.advance(145000))
    assert outputs and outputs[-1].reason == "gap"


@pytest.mark.parametrize("value", ["off", "unavailable"])
def test_same_millisecond_contact_reversal_cancels_opening(tmp_path, value):
    _, _, binding, ref = setup_store(tmp_path)
    m = module("memory_contact")
    tracker = m.ContactTracker(binding)
    for role, state, at in [
        ("contact", "off", 1),
        ("co2", 1200, 1000),
        ("contact", "on", 50000),
        ("contact", value, 50000),
    ]:
        assert not tracker.feed(m.Report(role, state, at, ref))
    assert not tracker.advance(80000)
    assert tracker.edge is None
