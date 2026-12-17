import sqlite3
import pytest
from test_controls import module


def test_open_rejects_wrong_identity_without_mutation(tmp_path):
    Store = module("memory_store").Store
    store = Store(tmp_path, "home")
    first = store.open()
    assert first.schema == 1 and first.sequence == 0
    assert store.open().generation == first.generation
    before = store.path.read_bytes()
    assert Store(tmp_path, "other").open().state == "foreign"
    assert store.path.read_bytes() == before
    with pytest.raises(RuntimeError):

        def fault(db):
            db.execute("update meta set sequence=25")
            raise RuntimeError()

        store.run(True, fault)
    assert store.health().sequence == 0
    with sqlite3.connect(store.path) as db:
        db.execute("pragma user_version=2")
    before = store.path.read_bytes()
    assert store.open().state == "newer_schema"
    assert store.path.read_bytes() == before


def test_reject_unsafe_path_and_corruption(tmp_path):
    store = module("memory_store").Store(tmp_path, "home")
    store.path.parent.symlink_to(tmp_path)
    assert store.open().state == "unsafe"
    store.path.parent.unlink()
    store.path.parent.mkdir()
    store.path.write_bytes(b"corrupt data")
    assert store.open().state == "corrupt"
    assert store.path.read_bytes() == b"corrupt data"


def test_exclusive_ownership(tmp_path):
    Store = module("memory_store").Store
    one, two = Store(tmp_path, "a"), Store(tmp_path, "a")
    with one.exclusive():
        with pytest.raises(BlockingIOError):
            with two.exclusive():
                pytest.fail()


def test_reopen_after_interrupted_write(tmp_path):
    import subprocess
    import sys

    store = module("memory_store").Store(tmp_path, "home")
    original = store.open()
    # A writer that exits without closing after a spill leaves a hot journal.
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("pragma cache_size=2")
db.execute("begin immediate")
db.execute("update meta set sequence=23")
db.execute("create table unfinished(payload blob)")
db.execute("insert into unfinished values(zeroblob(262144))")
os._exit(0)
""",
            str(store.path),
        ],
        check=True,
    )
    with store.exclusive():
        reopened = store.open()
    assert reopened.state == "ready"
    assert (reopened.sequence, reopened.generation) == (0, original.generation)
