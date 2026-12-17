"""One private local SQLite file. All I/O runs in an executor."""

from contextlib import contextmanager, closing
from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import shutil
import sqlite3


_SCHEMA = """
CREATE TABLE meta(installation TEXT PRIMARY KEY, generation TEXT NOT NULL, sequence INTEGER, secret BLOB);
CREATE TABLE settings(name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE sources(key TEXT, revision INTEGER, identity TEXT, active INTEGER, PRIMARY KEY(key,revision));
CREATE UNIQUE INDEX active_revision ON sources(key) WHERE active=1;
CREATE TABLE observations(id TEXT PRIMARY KEY, method TEXT, scope TEXT, start INTEGER, end INTEGER,
 quality TEXT, reason TEXT, initial REAL, final REAL, delta REAL, context TEXT);
CREATE INDEX observation_age ON observations(quality,end);
CREATE INDEX recent ON observations(scope,end DESC);
CREATE TABLE months(scope TEXT,month TEXT,n INTEGER DEFAULT 0,total REAL DEFAULT 0,
 low REAL,high REAL,negative INTEGER DEFAULT 0,positive INTEGER DEFAULT 0,
 expired_bad INTEGER DEFAULT 0,sealed INTEGER DEFAULT 0,updated INTEGER,PRIMARY KEY(scope,month));
CREATE INDEX months_age ON months(month);
CREATE TABLE diagnostics(at INTEGER, code TEXT);
PRAGMA user_version=1;
"""


@dataclass(frozen=True)
class Health:
    state: str
    schema: int = 0
    generation: str = ""
    sequence: int = 0
    size: int = 0
    free_pages: int = 0
    live_ratio: float = 0
    available: int = 0


def setting(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
    return row[0] if row else default


def put(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))


def verify_db(db):
    if (
        db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("Database integrity failure")


class Store:
    def __init__(self, root, installation_id, limit_bytes=268435456):
        self.path = Path(root) / ".domosenso_frame" / "home_memory_air.sqlite3"
        self.installation = installation_id
        self.limit = limit_bytes

    def prepare(self):
        directory = self.path.parent
        if directory.is_symlink() or self.path.is_symlink():
            raise ValueError("Unsafe memory path")
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)

    @contextmanager
    def exclusive(self):
        import fcntl

        self.prepare()
        fd = os.open(
            self.path.with_suffix(".lock"),
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def _connect(self, write):
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise ValueError("Unsafe memory path")
        mode = "rw" if write else "ro"
        return sqlite3.connect(
            self.path.absolute().as_uri() + "?mode=" + mode,
            uri=True,
            timeout=0.25,
            isolation_level=None,
        )

    def _policy(self, db):
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise ValueError("Unsupported journal")
        pages = self.limit // db.execute("PRAGMA page_size").fetchone()[0]
        if (
            pages <= 0
            or db.execute(f"PRAGMA max_page_count={pages}").fetchone()[0] != pages
        ):
            raise ValueError("File exceeds budget")

    def open(self):
        try:
            self.prepare()
            if not self.path.exists():
                if shutil.disk_usage(self.path.parent).free < 2**20:
                    return Health("low_space")
                temp = self.path.with_suffix("." + secrets.token_hex(8))
                temp.touch(mode=0o600, exist_ok=False)
                try:
                    with closing(sqlite3.connect(temp)) as db:
                        self._policy(db)
                        db.executescript("BEGIN IMMEDIATE;" + _SCHEMA)
                        db.execute(
                            "INSERT INTO meta VALUES(?,?,0,?)",
                            (
                                self.installation,
                                secrets.token_hex(16),
                                secrets.token_bytes(32),
                            ),
                        )
                        db.commit()
                        verify_db(db)
                    os.link(temp, self.path)
                finally:
                    temp.unlink(missing_ok=True)
            # SQLite needs write access to roll back an interrupted transaction
            # before the first read. The startup caller holds the exclusive lock.
            with closing(self._connect(True)) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version != 1:
                    return Health("newer_schema" if version > 1 else "unknown_schema")
                if db.execute("SELECT installation FROM meta").fetchall() != [
                    (self.installation,)
                ]:
                    return Health("foreign")
                verify_db(db)
            self.path.chmod(0o600)
            return self.health()
        except sqlite3.DatabaseError as exc:
            if getattr(exc, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                return Health("locked")
            return Health("corrupt")
        except (ValueError, OSError):
            return Health("unsafe")

    def run(self, write, op):
        with closing(self._connect(write)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1 or db.execute(
                "SELECT installation FROM meta"
            ).fetchall() != [(self.installation,)]:
                raise ValueError("Unexpected database")
            if write:
                self._policy(db)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            result = op(db)
            if write and db.total_changes:
                db.execute("UPDATE meta SET sequence=sequence+1")
            db.commit()
            return result

    def health(self):
        def read(db):
            generation, seq = db.execute(
                "SELECT generation,sequence FROM meta"
            ).fetchone()
            page, count, free = (
                db.execute("PRAGMA " + name).fetchone()[0]
                for name in ("page_size", "page_count", "freelist_count")
            )
            return Health(
                "ready",
                1,
                generation,
                seq,
                count * page,
                free,
                (count - free) * page / self.limit,
                shutil.disk_usage(self.path.parent).free,
            )

        return self.run(False, read)
