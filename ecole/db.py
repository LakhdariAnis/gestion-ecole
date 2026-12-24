"""The database of the school: one SQLite file, made and filled the first time it is opened."""
import itertools
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = 7


class Newer(RuntimeError):
    """The file was made by a newer version of the program."""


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


def start_values():
    """A new school in memory: the values that the program starts with."""
    db = sqlite3.connect(":memory:", autocommit=True)
    db.row_factory = sqlite3.Row
    _create(db)
    return db


def copy(name):
    """Copy the file as it is on the disk, without the change that is not finished, to data/copies/."""
    copies = path().parent / "copies"
    copies.mkdir(exist_ok=True)
    file = copies / f"ecole-{datetime.now():%Y-%m-%d-%H%M%S}-{name}.db"
    # Read by another connection: backup() waits for ever on one that is in the middle of a change.
    with closing(sqlite3.connect(path())) as before, closing(sqlite3.connect(file)) as made:
        before.backup(made)


def _create(db):
    db.execute("BEGIN IMMEDIATE")
    if _version(db) == 0:  # another process may have made it while this one waited
        db.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))
        for table, rows in json.loads((HERE / "seed.json").read_text(encoding="utf-8")).items():
            for row in rows:
                _insert(db, table, row)
        db.execute(f"PRAGMA user_version = {VERSION}")
    db.execute("COMMIT")


def _upgrade(db):
    """To the newest version, after a copy of the file as it was."""
    db.execute("BEGIN IMMEDIATE")
    if _version(db) < VERSION:  # another process may have done it while this one waited
        copy(f"v{_version(db)}")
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
    db.execute("COMMIT")


def _insert(db, table, row):
    """Insert a row of seed.json. A list as a value stands for one row per item."""
    marks = ", ".join("?" * len(row))
    sql = f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})"
    lists = [value if isinstance(value, list) else [value] for value in row.values()]
    db.executemany(sql, itertools.product(*lists))
