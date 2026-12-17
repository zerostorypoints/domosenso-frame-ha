from datetime import datetime, timezone
from test_controls import module
from memory_support import setup_store

DAY = 86400000


def test_day_31_stays_open_and_summary_survives_detail(tmp_path):
    store, r, _, ref = setup_store(tmp_path)
    m = module("memory_retention")

    def exercise(db):
        bad = r.Observation(ref, 0, 0, quality="incomplete", reason="gap")
        r.apply(db, bad)
        assert m.sweep(db, 30 * DAY - 1).processed == 0
        assert m.sweep(db, 30 * DAY).processed == 1
        jan = r.month(db, bad.scope, "1970-01")
        assert jan["expiredBad"] == 1 and not jan["summaryOnly"]
        r.apply(db, r.Observation(ref, 30 * DAY, 31 * DAY - 1, 1250, 810, "complete"))
        for day in range(60, 431, 30):
            assert not m.sweep(db, day * DAY).suspended
        assert m.sweep(db, 431 * DAY - 2).processed == 0
        assert m.sweep(db, 431 * DAY - 1).processed == 1
        assert m.sweep(db, 431 * DAY - 1).processed == 0
        bucket = r.month(db, bad.scope, "1970-01")
        assert bucket["mean"] == -440 and bucket["summaryOnly"]
        for day in range(460, 1201, 20):
            assert not m.sweep(db, day * DAY).suspended
        assert not r.month(db, bad.scope, "1970-01")

    store.run(True, exercise)


def test_cutoffs_and_batches(tmp_path):
    store, r, _, ref = setup_store(tmp_path)
    m = module("memory_retention")
    dt = datetime(2024, 2, 29, 12, tzinfo=timezone.utc)
    assert m.cutoffs(int(dt.timestamp() * 1000)).month == "2021-03"

    def exercise(db):
        db.executemany("insert into diagnostics values(?,?)", [(0, "gap")] * 501)
        assert [m.sweep(db, 7 * DAY).processed for _ in range(4)] == [250, 250, 1, 0]

    store.run(True, exercise)


def test_jump_between_runs_cannot_expire_history(tmp_path):
    store, r, _, ref = setup_store(tmp_path)
    m = module("memory_retention")
    store.run(
        True, lambda db: r.apply(db, r.Observation(ref, 0, 1, 900, 800, "complete"))
    )
    store.run(True, lambda db: m.sweep(db, DAY))
    result = store.run(True, lambda db: m.sweep(db, 1460 * DAY))
    assert result.suspended and not result.processed
    assert (
        store.run(
            False, lambda db: db.execute("select count(*) from months").fetchone()[0]
        )
        == 1
    )


def test_long_shutdown_needs_a_stable_day_not_an_operator(tmp_path):
    store, _, _, _ = setup_store(tmp_path)
    m = module("memory_retention")

    def exercise(db):
        assert not m.sweep(db, DAY).suspended
        assert m.sweep(db, 90 * DAY).suspended
        assert m.sweep(db, 90 * DAY + 1).suspended
        assert not m.sweep(db, 91 * DAY, stable_day=True).suspended
        assert not m.sweep(db, 92 * DAY).suspended

    store.run(True, exercise)
