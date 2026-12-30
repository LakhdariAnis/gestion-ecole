"""The database of the school: one SQLite file, made and filled the first time it is opened."""
import itertools
import errno
import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = 19
MAIN = {"school", "groups", "lines", "sessions"}  # tables that a file of every version has
HARD = "الحصص الصعبة"  # the set behind the box «في الفترة الأولى» of the page hours
LOOKED = ("school", "times", "rooms", "teachers", "groups", "links", "sheets")  # the stages in the table looked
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


def _seed():
    return json.loads((HERE / "seed.json").read_text(encoding="utf-8"))


def of_inspector():
    """The ids of the starting rules that are on the sheet of the inspector."""
    return [rule["id"] for rule in _seed()["rules"] if rule.get("inspector")]


def _create(db):
    db.execute("BEGIN IMMEDIATE")
    if _version(db) == 0:  # another process may have made it while this one waited
        db.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))
        seed = _seed()
        orders = seed.pop("orders")
        for table, rows in seed.items():
            for row in rows:
                row.pop("inspector", None)
                in_sets = row.pop("set_id", []) if table == "lines" else []  # one or a list
                last = db.execute(f"SELECT coalesce(max(rowid), 0) FROM {table}").fetchone()[0]
                _insert(db, table, row)
                for in_set in in_sets if isinstance(in_sets, list) else [in_sets]:
                    db.execute("INSERT INTO members (set_id, line_id) SELECT ?, id FROM lines WHERE id > ?", [in_set, last])
        for order in orders:
            levels = order["level_id"]
            for level in levels if isinstance(levels, list) else [levels]:
                lines = dict(db.execute("SELECT label, id FROM lines WHERE level_id = ? AND subject_id = ?",
                                        [level, order["subject_id"]]).fetchall())
                put_order(db, level, order["subject_id"], order["mode"],
                          [("any", [lines[label] for label in box]) for box in order["boxes"]])
        db.execute(f"PRAGMA user_version = {VERSION}")
    db.execute("COMMIT")


def put_order(db, level, subject, mode, boxes):
    """A new order in the week. boxes: (arrow to the next one, the line of each card)."""
    order, = db.execute("INSERT INTO orders (level_id, subject_id, mode) VALUES (?, ?, ?) RETURNING id",
                        [level, subject, mode]).fetchone()
    for number, (arrow, lines) in enumerate(boxes, 1):
        box, = db.execute("INSERT INTO boxes (order_id, number, arrow) VALUES (?, ?, ?) RETURNING id",
                          [order, number, arrow if number < len(boxes) else "any"]).fetchone()
        db.executemany("INSERT INTO cards VALUES (?, ?, ?)", [(box, line, n) for line, n in Counter(lines).items()])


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
        for kind in _seed()["kinds"]:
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
        for row in _seed()["school"]:
            if row["key"].startswith("word_"):
                db.execute("INSERT OR IGNORE INTO school VALUES (?, ?)", [row["key"], row["value"]])
        db.execute("PRAGMA user_version = 14")
    if _version(db) == 14:
        db.execute("""CREATE TABLE sets (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> '')
) STRICT""")
        db.execute("""CREATE TABLE members (
    id INTEGER PRIMARY KEY,
    set_id INTEGER NOT NULL REFERENCES sets (id) ON DELETE CASCADE,
    subject_id INTEGER REFERENCES subjects (id) ON DELETE CASCADE,
    line_id INTEGER REFERENCES lines (id) ON DELETE CASCADE,
    UNIQUE (set_id, subject_id),
    UNIQUE (set_id, line_id),
    CHECK ((subject_id IS NULL) <> (line_id IS NULL))
) STRICT""")
        db.execute("""CREATE TABLE rules (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL CHECK (type IN ('together', 'next', 'not_same_day', 'not_next_day', 'part', 'place', 'not_after', 'days')),
    mode TEXT NOT NULL CHECK (mode IN ('strict', 'preferred', 'off')),
    set_a INTEGER REFERENCES sets (id) ON DELETE CASCADE,
    subject_a INTEGER REFERENCES subjects (id) ON DELETE CASCADE,
    set_b INTEGER REFERENCES sets (id) ON DELETE CASCADE,
    subject_b INTEGER REFERENCES subjects (id) ON DELETE CASCADE,
    choice TEXT NOT NULL DEFAULT '',
    all_levels INTEGER NOT NULL DEFAULT 1 CHECK (all_levels IN (0, 1)),
    copied INTEGER NOT NULL DEFAULT 0 CHECK (copied IN (0, 1)),
    CHECK ((set_a IS NULL) <> (subject_a IS NULL)),
    CHECK (CASE WHEN type IN ('together', 'next', 'not_same_day', 'not_after') THEN (set_b IS NULL) <> (subject_b IS NULL)
                WHEN type = 'not_next_day' THEN set_b IS NULL OR subject_b IS NULL
                ELSE set_b IS NULL AND subject_b IS NULL END),
    CHECK (CASE type WHEN 'part' THEN choice IN ('first', 'second')
                     WHEN 'place' THEN choice IN ('first', 'last', 'either') ELSE choice = '' END),
    CHECK (set_a <> set_b),
    CHECK (subject_a <> subject_b)
) STRICT""")
        db.execute("""CREATE TABLE rule_levels (
    rule_id INTEGER NOT NULL REFERENCES rules (id) ON DELETE CASCADE,
    level_id INTEGER NOT NULL REFERENCES levels (id) ON DELETE CASCADE,
    PRIMARY KEY (rule_id, level_id)
) STRICT""")
        db.execute("""CREATE TABLE rule_days (
    rule_id INTEGER NOT NULL REFERENCES rules (id) ON DELETE CASCADE,
    day_id INTEGER NOT NULL REFERENCES days (id),
    PRIMARY KEY (rule_id, day_id)
) STRICT""")
        db.execute("""CREATE TRIGGER rule_levels_insert BEFORE INSERT ON rule_levels
WHEN (SELECT all_levels FROM rules WHERE id = NEW.rule_id)
BEGIN
    SELECT RAISE(ABORT, 'the rule is for all levels');
END""")
        db.execute("""CREATE TRIGGER rule_days_insert BEFORE INSERT ON rule_days
WHEN (SELECT type FROM rules WHERE id = NEW.rule_id) <> 'days'
BEGIN
    SELECT RAISE(ABORT, 'a rule of this type has no days');
END""")
        db.execute("""CREATE TRIGGER rules_update BEFORE UPDATE ON rules
WHEN NEW.all_levels AND EXISTS (SELECT 1 FROM rule_levels WHERE rule_id = OLD.id)
  OR NEW.type <> 'days' AND EXISTS (SELECT 1 FROM rule_days WHERE rule_id = OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'the rule still has levels or days');
END""")
        db.execute("PRAGMA user_version = 15")
    if _version(db) == 15:
        _copy_rules(db)
        db.execute("DROP TABLE pairs")
        for table, column in (("subjects", "edge"), ("subjects", "edge_rule"), ("lines", "morning"), ("rules", "copied")):
            db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        db.execute("DELETE FROM school WHERE key = 'morning'")
        db.execute("PRAGMA user_version = 16")
    if _version(db) == 16:
        db.execute("""CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    level_id INTEGER NOT NULL REFERENCES levels (id) ON DELETE CASCADE,
    subject_id INTEGER NOT NULL REFERENCES subjects (id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('strict', 'preferred', 'off')),
    UNIQUE (level_id, subject_id)
) STRICT""")
        db.execute("""CREATE TABLE boxes (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    arrow TEXT NOT NULL DEFAULT 'any' CHECK (arrow IN ('any', 'day', 'next')),
    UNIQUE (order_id, number)
) STRICT""")
        db.execute("""CREATE TABLE cards (
    box_id INTEGER NOT NULL REFERENCES boxes (id) ON DELETE CASCADE,
    line_id INTEGER NOT NULL REFERENCES lines (id) ON DELETE CASCADE,
    count INTEGER NOT NULL CHECK (count > 0),
    PRIMARY KEY (box_id, line_id)
) STRICT""")
        db.execute("""CREATE TRIGGER cards_insert BEFORE INSERT ON cards
WHEN NOT EXISTS (
    SELECT 1 FROM lines n JOIN orders o USING (level_id, subject_id) JOIN boxes b ON b.order_id = o.id
    WHERE n.id = NEW.line_id AND b.id = NEW.box_id
      AND NEW.count + (SELECT coalesce(sum(count), 0) FROM cards WHERE line_id = n.id) <= n.count
)
BEGIN
    SELECT RAISE(ABORT, 'more cards than sessions');
END""")
        db.execute("""CREATE TRIGGER cards_update BEFORE UPDATE ON cards
WHEN NEW.box_id <> OLD.box_id OR NEW.line_id <> OLD.line_id
  OR NEW.count - OLD.count + (SELECT sum(count) FROM cards WHERE line_id = OLD.line_id) > (SELECT count FROM lines WHERE id = OLD.line_id)
BEGIN
    SELECT RAISE(ABORT, 'more cards than sessions');
END""")
        db.execute("""CREATE TRIGGER lines_moved AFTER UPDATE OF level_id, subject_id ON lines
WHEN NEW.level_id IS NOT OLD.level_id OR NEW.subject_id <> OLD.subject_id
BEGIN
    DELETE FROM cards WHERE line_id = NEW.id;
END""")
        db.execute("""CREATE TRIGGER lines_fewer AFTER UPDATE OF count ON lines
WHEN NEW.count < OLD.count
BEGIN
    DELETE FROM cards WHERE line_id = NEW.id AND NEW.count <= (
        SELECT coalesce(sum(c.count), 0) FROM cards c JOIN boxes b ON b.id = c.box_id
        WHERE c.line_id = NEW.id AND b.number < (SELECT number FROM boxes WHERE id = cards.box_id));
    UPDATE cards SET count = count - ((SELECT sum(count) FROM cards WHERE line_id = NEW.id) - NEW.count)
    WHERE line_id = NEW.id AND NEW.count < (SELECT sum(count) FROM cards WHERE line_id = NEW.id)
      AND box_id = (SELECT b.id FROM boxes b JOIN cards c ON c.box_id = b.id WHERE c.line_id = NEW.id ORDER BY b.number DESC LIMIT 1);
END""")
        db.execute("""CREATE TRIGGER cards_delete AFTER DELETE ON cards
WHEN NOT EXISTS (SELECT 1 FROM cards WHERE box_id = OLD.box_id)
BEGIN
    DELETE FROM boxes WHERE id = OLD.box_id;
END""")
        db.execute("""CREATE TRIGGER boxes_delete AFTER DELETE ON boxes
BEGIN
    UPDATE boxes SET arrow = 'any' WHERE order_id = OLD.order_id AND number = OLD.number - 1;
    UPDATE boxes SET number = -number WHERE order_id = OLD.order_id AND number > OLD.number;
    UPDATE boxes SET number = -number - 1 WHERE order_id = OLD.order_id AND number < 0;
    DELETE FROM orders WHERE id = OLD.order_id AND NOT EXISTS (SELECT 1 FROM boxes WHERE order_id = OLD.order_id);
END""")
        db.execute("PRAGMA user_version = 17")
    if _version(db) == 17:
        db.execute("""CREATE TABLE looked (
    stage TEXT PRIMARY KEY
) STRICT""")
        db.execute("""CREATE TABLE ready_levels (
    level_id INTEGER PRIMARY KEY REFERENCES levels (id) ON DELETE CASCADE
) STRICT""")
        # He went all the way already.
        if db.execute("SELECT 1 FROM sessions").fetchone():
            db.executemany("INSERT INTO looked VALUES (?)", [(stage,) for stage in LOOKED])
            db.execute("INSERT INTO ready_levels SELECT id FROM levels ORDER BY id")
        db.execute("PRAGMA user_version = 18")
    if _version(db) == 18:
        # The longest time of a search is gone: now it ends when nothing better comes.
        db.execute("DELETE FROM school WHERE key = 'solver_seconds'")
        db.execute("INSERT OR IGNORE INTO school VALUES ('search_minutes', '10')")
        db.execute("PRAGMA user_version = 19")
    db.execute("COMMIT")


def _copy_rules(db):
    """The rules of subjects.edge, pairs, lines.morning and school.morning as rows of the table rules, off or not.
    A file of version 15 has such rows already, from before his last changes: they are made again."""
    db.execute("DELETE FROM rules WHERE copied")
    add = "INSERT INTO rules (type, mode, set_a, subject_a, subject_b, choice, copied) VALUES (?, ?, ?, ?, ?, ?, 1)"
    db.execute("INSERT OR IGNORE INTO sets (name) VALUES (?)", [HARD])
    hard, = db.execute("SELECT id FROM sets WHERE name = ?", [HARD]).fetchone()
    db.execute("DELETE FROM members WHERE set_id = ?", [hard])
    db.execute("INSERT INTO members (set_id, line_id) SELECT ?, id FROM lines WHERE morning AND level_id ORDER BY id", [hard])
    mode = db.execute("SELECT value FROM school WHERE key = 'morning'").fetchone()
    db.execute(add, ["part", mode[0] if mode else "preferred", hard, None, None, "first"])
    for id, edge in db.execute("SELECT id, edge FROM subjects WHERE edge_rule OR edge <> 'off' ORDER BY id").fetchall():
        db.execute(add, ["place", edge, None, id, None, "either"])
    pairs = db.execute("SELECT subject_a, subject_b, same_day, alternate FROM pairs ORDER BY id").fetchall()
    for a, b, mode, _ in pairs:
        db.execute(add, ["not_same_day", mode, None, a, b, ""])
    # Until now a subject in several pairs counted once, with its strictest mode: the first rule has it, the others do not.
    # Except when they are about levels where the first one does nothing.
    levels, kept = {}, {}
    for level, subject in db.execute("SELECT level_id, subject_id FROM lines WHERE level_id"):
        levels.setdefault(subject, set()).add(level)
    for a, b, _, mode in sorted(pairs, key=lambda pair: ("strict", "preferred", "off").index(pair[3])):
        left = [a, b]
        if mode != "off":
            here = levels.get(a, set()) & levels.get(b, set())
            left = [s for s in left if s not in kept or not here <= kept[s]]
            for s in left:
                kept.setdefault(s, set()).update(here)
        if left:
            db.execute(add, ["not_next_day", mode, None, left[0], left[1] if left[1:] else None, ""])


def _insert(db, table, row):
    """Insert a row of seed.json. A list as a value stands for one row per item."""
    marks = ", ".join("?" * len(row))
    sql = f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})"
    lists = [value if isinstance(value, list) else [value] for value in row.values()]
    db.executemany(sql, itertools.product(*lists))
