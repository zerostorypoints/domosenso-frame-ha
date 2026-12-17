from dataclasses import replace

import pytest
from memory_support import setup_store


def test_finalize_once_and_correct_in_one_transaction(tmp_path):
    store, r, binding, ref = setup_store(tmp_path)

    def check(db):
        pending = r.Observation(ref, 0)
        done = replace(pending, end=900000, initial=1250, final=810, quality="complete")
        assert r.apply(db, pending) == "pending"
        assert r.apply(db, done) == "finalized"
        assert r.apply(db, done) == "duplicate"
        result = r.month(db, done.scope, "1970-01")
        assert (result["count"], result["mean"], result["negative"]) == (1, -440, 1)
        with pytest.raises(ValueError):
            r.apply(db, replace(done, final=float("nan")))
        with pytest.raises(ValueError, match="Invalid ppm"):
            r.apply(db, replace(done, start=2, initial=0))
        for n in (0, 1):
            r.apply(db, replace(done, start=n + 10, final=1250 + n))
        assert r.month(db, done.scope, "1970-01")["count"] == 3
        assert r.resolve_source(db, binding, ("A", "B"), 1) == ref
        assert r.resolve_source(db, binding, ("X", "B"), 2).revision > ref.revision
        with pytest.raises(ValueError):
            r.apply(db, replace(done, start=18))

    store.run(True, check)
