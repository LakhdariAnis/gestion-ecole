"""The database of the school: one SQLite file, made and filled the first time it is opened."""
import itertools
import json
import os
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = 3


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
        if _version(db) in (1, 2):
            _upgrade(db)
        if _version(db) != VERSION:
            raise RuntimeError(f"{file}: schema version {_version(db)}, this program knows {VERSION}")
        db.autocommit = sqlite3.LEGACY_TRANSACTION_CONTROL
    except BaseException:
        db.close()  # also rolls back a half-made database
        raise
    return db


def _version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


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
    """To version 3."""
    db.execute("BEGIN IMMEDIATE")
    if _version(db) == 1:
        db.execute("ALTER TABLE lines ADD COLUMN morning INTEGER NOT NULL DEFAULT 0 CHECK (morning IN (0, 1))")
        db.execute("PRAGMA user_version = 2")
    if _version(db) == 2:
        db.execute("INSERT OR IGNORE INTO school VALUES ('solver_seconds', '60')")
        db.execute("PRAGMA user_version = 3")
    db.execute("COMMIT")


def _insert(db, table, row):
    """Insert a row of seed.json. A list as a value stands for one row per item."""
    marks = ", ".join("?" * len(row))
    sql = f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})"
    lists = [value if isinstance(value, list) else [value] for value in row.values()]
    db.executemany(sql, itertools.product(*lists))
