"""The database of the school: one SQLite file, made and filled the first time it is opened."""
import itertools
import errno
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = 14
MAIN = {"school", "groups", "lines", "sessions"}  # tables that a file of every version has
KEPT = 30  # copies, and the newest one of each month
COPY = re.compile(r"ecole-(\d{4}-\d\d)-\d\d-\d{6}-([a-z0-9-]+)\.db")


class Newer(RuntimeError):
    """The file was made by a newer version of the program."""


class Broken(RuntimeError):
    """The file is damaged or lost, or not of this program. Copies may be there: see ecole/copies.py."""


class Empty(Broken):
    """Nothing was ever saved in the file."""


def not_written(error):
    """Why the disk took nothing: 'full', 'read_only', or None when it is something else."""
    if isinstance(error, sqlite3.Error):
        code = (getattr(error, "sqlite_errorcode", None) or 0) & 0xFF
        return {sqlite3.SQLITE_FULL: "full", sqlite3.SQLITE_READONLY: "read_only",
                sqlite3.SQLITE_CANTOPEN: "read_only"}.get(code)
    if isinstance(error, OSError):
        return {errno.ENOSPC: "full", errno.EACCES: "read_only", errno.EPERM: "read_only",
                errno.EROFS: "read_only"}.get(error.errno)
    return None


def path():
    return Path(os.environ.get("ECOLE_DATA") or HERE.parent / "data") / "ecole.db"


def connect():
    """Open the database. Use `with db:` around writes, and close it when done."""
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    # Autocommit until the file is ready: otherwise executescript() commits in the middle of _create().
    db = sqlite3.connect(file, autocommit=True)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        # Asked again after the look at the folder: another process may have made the file, and its first copy.
        if _version(db) == 0 and had_school() and _version(db) == 0:
            raise Broken(f"{file} is lost: there are copies of a school")
        if _version(db) == 0:
            _create(db)
        if _version(db) in range(1, VERSION):
            _upgrade(db)
        if _version(db) != VERSION:
            raise Newer(f"{file}: schema version {_version(db)}, this program knows {VERSION}")
        db.autocommit = sqlite3.LEGACY_TRANSACTION_CONTROL
    except BaseException:
        db.close()  # also rolls back a half-made database
        raise
    return db


def _version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def had_school():
    """Whether there was a school before in this folder: then a new one must never be made in silence."""
    return bool(copies()) or any(path().parent.glob("broken-*.db"))


def examine(db):
    """Refuse a file that is damaged, not of this program, or newer than it."""
    try:
        damage = db.execute("PRAGMA integrity_check(1)").fetchone()[0]
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.OperationalError:  # it cannot be read now: that says nothing about the file
        raise
    except sqlite3.DatabaseError as error:
        raise Broken(str(error)) from error
    if damage != "ok":
        raise Broken(damage)
    if not tables and not _version(db):
        raise Empty("no tables")
    if not MAIN <= tables or _version(db) < 1:
        raise Broken("not a database of this program")
    if _version(db) > VERSION:
        raise Newer(f"schema version {_version(db)}, this program knows {VERSION}")


def start_values():
    """A new school in memory: the values that the program starts with."""
    db = sqlite3.connect(":memory:", autocommit=True)
    db.row_factory = sqlite3.Row
    _create(db)
    return db


def copies():
    """The files of data/copies/, newest first."""
    return sorted((f for f in (path().parent / "copies").glob("*.db") if COPY.fullmatch(f.name)), reverse=True)


def copy(name):
    """Copy the file as it is on the disk, without the change that is not finished, to data/copies/.

    name: why, see REASONS in ecole/copies.py."""
    folder = path().parent / "copies"
    folder.mkdir(exist_ok=True)
    now = datetime.now()
    while any(folder.glob(f"ecole-{now:%Y-%m-%d-%H%M%S}-*.db")):  # so that the names are in the order of the copies
        now += timedelta(seconds=1)
    file = folder / f"ecole-{now:%Y-%m-%d-%H%M%S}-{name}.db"
    half = file.with_suffix(".part")  # a copy that was stopped in the middle is never taken for a good one
    # Read by another connection: backup() waits for ever on one that is in the middle of a change.
    with closing(sqlite3.connect(path())) as before, closing(sqlite3.connect(half)) as made:
        before.backup(made)
    half.replace(file)
    _clean()


def _clean():
    months = set()
    for i, file in enumerate(copies()):
        month = COPY.fullmatch(file.name)[1]
        if i >= KEPT and month in months:
            file.unlink(missing_ok=True)
        months.add(month)
    for half in (path().parent / "copies").glob("*.part*"):
        half.unlink(missing_ok=True)


def _create(db):
    db.execute("BEGIN IMMEDIATE")
    if _version(db) == 0:  # another process may have made it while this one waited
        db.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))
        for table, rows in json.loads((HERE / "seed.json").read_text(encoding="utf-8")).items():
            for row in rows:
                _insert(db, table, row)
        db.execute(f"PRAGMA user_version = {VERSION}")
    db.execute("COMMIT")


def _upgrade(db, first=copy):
    """To the newest version, after a copy of the file as it was."""
    db.execute("BEGIN IMMEDIATE")
    if _version(db) < VERSION:  # another process may have done it while this one waited
        first(f"v{_version(db)}")
    if _version(db) == 1:
        db.execute("ALTER TABLE lines ADD COLUMN morning INTEGER NOT NULL DEFAULT 0 CHECK (morning IN (0, 1))")
        db.execute("PRAGMA user_version = 2")
    if _version(db) == 2:
        db.execute("INSERT OR IGNORE INTO school VALUES ('solver_seconds', '60')")
        db.execute("PRAGMA user_version = 3")
    if _version(db) == 3:
        # level_id may be empty now. A new column, because SQLite cannot take NOT NULL away from the old one.
        db.execute("ALTER TABLE lines RENAME COLUMN level_id TO old_level_id")
        db.execute("ALTER TABLE lines ADD COLUMN level_id INTEGER REFERENCES levels (id) ON DELETE CASCADE")
        db.execute("UPDATE lines SET level_id = old_level_id")
        db.execute("ALTER TABLE lines DROP COLUMN old_level_id")
        db.execute("PRAGMA user_version = 4")
    if _version(db) == 4:
        db.execute("ALTER TABLE subjects ADD COLUMN edge_rule INTEGER NOT NULL DEFAULT 0 CHECK (edge_rule IN (0, 1))")
        db.execute("UPDATE subjects SET edge_rule = 1 WHERE edge <> 'off'")
        db.execute("INSERT OR IGNORE INTO school VALUES ('director', '')")
        db.execute("PRAGMA user_version = 5")
    if _version(db) == 5:
        db.execute("ALTER TABLE kinds ADD COLUMN words TEXT NOT NULL DEFAULT ''")
        for kind in json.loads((HERE / "seed.json").read_text(encoding="utf-8"))["kinds"]:
            db.execute("UPDATE kinds SET words = ? WHERE name = ?", [kind["words"], kind["name"]])
        db.execute("PRAGMA user_version = 6")
    if _version(db) == 6:
        db.execute("CREATE TABLE moves (id INTEGER PRIMARY KEY, before TEXT NOT NULL) STRICT")
        db.execute("CREATE TRIGGER sessions_delete AFTER DELETE ON sessions BEGIN DELETE FROM moves; END")
        db.execute("PRAGMA user_version = 7")
    if _version(db) == 7:
        db.execute("""ALTER TABLE kinds ADD COLUMN free_afternoon TEXT NOT NULL DEFAULT 'off'
                      CHECK (free_afternoon IN ('strict', 'preferred', 'off'))""")
        db.execute("UPDATE kinds SET free_afternoon = 'preferred' WHERE homeroom")
        db.execute("PRAGMA user_version = 8")
    if _version(db) == 8:
        db.execute("""ALTER TABLE kinds ADD COLUMN no_holes TEXT NOT NULL DEFAULT 'off'
                      CHECK (no_holes IN ('preferred', 'off'))""")
        db.execute("UPDATE kinds SET no_holes = 'preferred' WHERE NOT homeroom")
        db.execute("PRAGMA user_version = 9")
    if _version(db) == 9:
        db.execute("""CREATE TABLE saved (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    date TEXT NOT NULL
) STRICT""")
        db.execute("""CREATE TABLE saved_sessions (
    saved_id INTEGER NOT NULL REFERENCES saved (id) ON DELETE CASCADE,
    group_id INTEGER REFERENCES groups (id) ON DELETE SET NULL,
    line_id INTEGER REFERENCES lines (id) ON DELETE SET NULL,
    day_id INTEGER REFERENCES days (id) ON DELETE SET NULL,
    start INTEGER NOT NULL,
    minutes INTEGER NOT NULL,
    locked INTEGER NOT NULL,
    group_title TEXT NOT NULL,
    subject TEXT NOT NULL
) STRICT""")
        db.execute("""CREATE TABLE saved_links (
    saved_id INTEGER NOT NULL REFERENCES saved (id) ON DELETE CASCADE,
    group_id INTEGER REFERENCES groups (id) ON DELETE SET NULL,
    kind_id INTEGER REFERENCES kinds (id) ON DELETE SET NULL,
    teacher_id INTEGER REFERENCES teachers (id) ON DELETE SET NULL,
    fixed INTEGER NOT NULL,
    group_title TEXT NOT NULL,
    teacher TEXT NOT NULL
) STRICT""")
        db.execute("PRAGMA user_version = 10")
    if _version(db) == 10:
        db.execute("ALTER TABLE saved ADD COLUMN sheets TEXT")
        db.execute("PRAGMA user_version = 11")
    if _version(db) == 11:
        db.execute("""CREATE TABLE busy (
    id INTEGER PRIMARY KEY,
    teacher_id INTEGER NOT NULL REFERENCES teachers (id) ON DELETE CASCADE,
    day_id INTEGER NOT NULL REFERENCES days (id) ON DELETE CASCADE,
    start INTEGER NOT NULL CHECK (start >= 0),
    end INTEGER NOT NULL CHECK (end <= 1440),
    mode TEXT NOT NULL DEFAULT 'strict' CHECK (mode IN ('strict', 'preferred')),
    UNIQUE (teacher_id, day_id, start, end),
    CHECK (start < end)
) STRICT""")
        db.execute("PRAGMA user_version = 12")
    if _version(db) == 12:
        db.execute("INSERT OR IGNORE INTO school VALUES ('morning', 'preferred')")
        db.execute("PRAGMA user_version = 13")
    if _version(db) == 13:
        for row in json.loads((HERE / "seed.json").read_text(encoding="utf-8"))["school"]:
            if row["key"].startswith("word_"):
                db.execute("INSERT OR IGNORE INTO school VALUES (?, ?)", [row["key"], row["value"]])
        db.execute("PRAGMA user_version = 14")
    db.execute("COMMIT")


def _insert(db, table, row):
    """Insert a row of seed.json. A list as a value stands for one row per item."""
    marks = ", ".join("?" * len(row))
    sql = f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})"
    lists = [value if isinstance(value, list) else [value] for value in row.values()]
    db.executemany(sql, itertools.product(*lists))
