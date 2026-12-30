import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest import mock

from ecole import db, wording

YEARS = ["السنة الأولى", "السنة الثانية", "السنة الثالثة", "السنة الرابعة", "السنة الخامسة"]
MINUTES = [21 * 60, 21 * 60, 21 * 60, 22 * 60 + 30, 22 * 60 + 30]
SESSIONS = [29, 30, 29, 32, 30]


START = [("part", "preferred", db.HARD, None, "first"),
         *(("place", "strict", subject, None, "either") for subject in (9, 10, 11)),
         ("not_same_day", "strict", 10, 11, ""), ("not_next_day", "preferred", 10, 11, "")]
INSPECTOR = [("part", "preferred", "درس الرياضيات", None, "first"), ("part", "preferred", "تطبيقات الرياضيات", None, "second"),
             ("place", "preferred", "مواد الإيقاظ", None, "last"), ("place", "preferred", 3, None, "first"),
             ("part", "preferred", 3, None, "first"), ("days", "preferred", "ألعاب رياضياتية", None, "")]  # without those with a set B


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, ECOLE_DATA=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.db = self.open()

    def open(self):
        con = db.connect()
        self.addCleanup(con.close)
        return con

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()[0]

    def before_inspector(self):
        """The starting rules as they were before those of the inspector."""
        if not self.one("SELECT count(*) FROM sets"):  # a school of its own: see tests/test_check.py
            return
        hard = {row[0] for row in self.db.execute("""SELECT line_id FROM members WHERE set_id = 1 UNION
                                                     SELECT id FROM lines WHERE subject_id = 2 AND label = ''""")}
        for sql in ("DELETE FROM rules WHERE id > 6", "DELETE FROM sets WHERE id > 1", "DELETE FROM members"):
            self.db.execute(sql)
        self.db.executemany("INSERT INTO members (set_id, line_id) VALUES (1, ?)", [(line,) for line in sorted(hard)])

    def before_stages(self):
        """The tables of version 17."""
        for name in ("looked", "ready_levels"):
            self.db.execute(f"DROP TABLE {name}")

    def before_orders(self):
        """The tables of version 16."""
        self.before_stages()
        for name in ("lines_moved", "lines_fewer"):
            self.db.execute(f"DROP TRIGGER {name}")
        for name in ("cards", "boxes", "orders"):
            self.db.execute(f"DROP TABLE {name}")

    def order(self, mode, arrows, *boxes, level=1, subject=1):
        """An order in the week, in the place of the one that is there. boxes: for each {line: how many of its sessions}. Returns its id."""
        with self.db:
            self.db.execute("DELETE FROM orders WHERE level_id = ? AND subject_id = ?", (level, subject))
            id, = self.db.execute("INSERT INTO orders (level_id, subject_id, mode) VALUES (?, ?, ?) RETURNING id",
                                  (level, subject, mode)).fetchone()
            for number, (box, arrow) in enumerate(zip(boxes, [*arrows, "any"], strict=True), 1):
                of, = self.db.execute("INSERT INTO boxes (order_id, number, arrow) VALUES (?, ?, ?) RETURNING id",
                                      (id, number, arrow)).fetchone()
                self.db.executemany("INSERT INTO cards VALUES (?, ?, ?)", [(of, line, n) for line, n in box.items()])
        return id

    def orders(self):
        """(level, subject, mode, boxes, arrows) of each."""
        return [(o["level_id"], o["subject_id"], o["mode"], list(o["boxes"]), list(o["arrows"])) for o in wording.of_orders(self.db)]

    def old_rules(self):
        """The rules in the columns of version 15 too, as until then."""
        self.before_orders()
        self.before_inspector()
        for sql in (
            "ALTER TABLE subjects ADD COLUMN edge TEXT NOT NULL DEFAULT 'off' CHECK (edge IN ('strict', 'preferred', 'off'))",
            "ALTER TABLE subjects ADD COLUMN edge_rule INTEGER NOT NULL DEFAULT 0 CHECK (edge_rule IN (0, 1))",
            "ALTER TABLE lines ADD COLUMN morning INTEGER NOT NULL DEFAULT 0 CHECK (morning IN (0, 1))",
            "ALTER TABLE rules ADD COLUMN copied INTEGER NOT NULL DEFAULT 0 CHECK (copied IN (0, 1))",
            """CREATE TABLE pairs (
                id INTEGER PRIMARY KEY,
                subject_a INTEGER NOT NULL REFERENCES subjects (id) ON DELETE CASCADE,
                subject_b INTEGER NOT NULL REFERENCES subjects (id) ON DELETE CASCADE,
                same_day TEXT NOT NULL DEFAULT 'off' CHECK (same_day IN ('strict', 'preferred', 'off')),
                alternate TEXT NOT NULL DEFAULT 'off' CHECK (alternate IN ('strict', 'preferred', 'off')),
                CHECK (subject_a <> subject_b)
            ) STRICT""",
            "CREATE UNIQUE INDEX pairs_once ON pairs (min(subject_a, subject_b), max(subject_a, subject_b))",
            """UPDATE subjects SET edge = r.mode, edge_rule = 1 FROM rules r
               WHERE r.type = 'place' AND r.choice = 'either' AND r.subject_a = subjects.id""",
            "UPDATE lines SET morning = 1 WHERE id IN (SELECT line_id FROM members)",
            """INSERT INTO pairs (subject_a, subject_b, same_day, alternate) SELECT a.subject_a, a.subject_b, a.mode, b.mode
               FROM rules a JOIN rules b USING (subject_a, subject_b) WHERE a.type = 'not_same_day' AND b.type = 'not_next_day'""",
            "INSERT INTO school SELECT 'morning', mode FROM rules WHERE type = 'part'",
            "UPDATE rules SET copied = 1",
        ):
            self.db.execute(sql)

    def drop_rules(self):
        """The tables of version 15 did not exist before, only the old columns."""
        self.old_rules()
        for table in ("members", "rule_levels", "rule_days", "rules", "sets"):
            self.db.execute(f"DROP TABLE {table}")

    def rules(self):
        """The rules for all levels: (type, mode, A, B, choice), a set as its name."""
        return [tuple(row) for row in self.db.execute("""
            SELECT r.type, r.mode, coalesce(s.name, r.subject_a), r.subject_b, r.choice FROM rules r
            LEFT JOIN sets s ON s.id = r.set_a WHERE all_levels AND set_b IS NULL ORDER BY r.id""")]

    def members(self, column="line_id"):
        return [row[0] for row in self.db.execute(f"SELECT {column} FROM members WHERE {column} ORDER BY 1")]

    def refused(self, sql, *args):
        with self.assertRaises(sqlite3.IntegrityError, msg=sql):
            self.db.execute(sql, args)


class Seed(Case):
    def test_hours_fill_the_times_of_every_shift(self):
        shifts = [r["id"] for r in self.db.execute("SELECT id FROM shifts")]
        self.assertEqual(len(shifts), 3)
        for name, minutes in zip(YEARS, MINUTES):
            level = self.one("SELECT id FROM levels WHERE name = ?", name)
            self.assertEqual(self.one("SELECT sum(minutes * count) FROM lines WHERE level_id = ?", level), minutes)
            for shift in shifts:
                with self.subTest(level=name, shift=shift):
                    self.assertEqual(self.one(
                        "SELECT sum(end - start) FROM blocks WHERE level_id = ? AND shift_id = ?", level, shift), minutes)

    def test_no_real_school(self):
        self.assertEqual({self.one("SELECT value FROM school WHERE key = ?", key)
                          for key in ("directorate", "district", "name", "director")}, {""})

    def test_number_of_sessions(self):
        found = [self.one("SELECT sum(count) FROM lines JOIN levels l ON l.id = level_id WHERE l.name = ?", name)
                 for name in YEARS]
        self.assertEqual(found, SESSIONS)

    def test_hours_of_shared_teachers(self):
        rows = self.db.execute("""
            SELECT k.id, sum(n.minutes * n.count) / 60.0 FROM groups g
            JOIN lines n ON n.level_id = g.level_id JOIN subjects s ON s.id = n.subject_id
            JOIN kinds k ON k.id = s.kind_id WHERE NOT k.homeroom GROUP BY k.id ORDER BY k.id""")
        self.assertEqual([r[1] for r in rows], [34, 20, 22])  # sport, French, English

    def test_groups_rooms_teachers(self):
        self.assertEqual(self.one("SELECT count(*) FROM rooms"), 16)
        self.assertEqual(self.one("SELECT count(*) FROM groups"), 24)
        self.assertEqual(self.one("SELECT count(*) FROM groups WHERE room_id IS NOT NULL"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM teachers"), 31)
        # Every group has its own homeroom teacher, and no shared teacher yet.
        self.assertEqual(self.one("SELECT count(DISTINCT teacher_id) FROM links"), 24)
        self.assertEqual(self.one("SELECT count(DISTINCT group_id) FROM links"), 24)
        self.assertEqual(self.one("SELECT count(*) FROM links JOIN kinds k ON k.id = kind_id WHERE NOT homeroom"), 0)

    def test_preschool_has_the_times_of_year_1(self):
        times = """SELECT shift_id, day_id, period, start, end FROM blocks JOIN levels l ON l.id = level_id
                   WHERE l.name = ? ORDER BY 1, 2, 4"""
        first, preschool = (list(map(tuple, self.db.execute(times, [name]))) for name in (YEARS[0], "التحضيري"))
        self.assertEqual(first, preschool)

    def test_colors_are_readable_and_differ_in_grey(self):
        greys = []
        for row in self.db.execute("SELECT color FROM subjects"):
            red, green, blue = bytes.fromhex(row["color"][1:])
            greys.append(0.299 * red + 0.587 * green + 0.114 * blue)
        greys.sort()
        self.assertGreater(greys[0], 160)
        self.assertGreater(min(b - a for a, b in zip(greys, greys[1:])), 7)


    def test_the_order_that_is_there(self):
        """How many cards are in boxes, and what stays free, because no source says it."""
        free = {1: {"إملاء": 1, "محفوظات": 2}, 2: {"قراءة": 2, "محفوظات": 2}, 3: {"محفوظات": 1},
                4: {"محفوظات": 1, "مطالعة": 1}, 5: {"محفوظات": 1, "مطالعة": 1}}
        orders = wording.of_orders(self.db)
        self.assertEqual({(o["level_id"], o["subject_id"], o["mode"]) for o in orders}, {(level, 1, "preferred") for level in free})
        for o in orders:
            self.assertEqual(set(o["arrows"]), {"any"})
            left = {n["label"]: n["count"] - sum(box.get(n["id"], 0) for box in o["boxes"]) for n in self.db.execute(
                "SELECT * FROM lines WHERE level_id = ? AND subject_id = 1", [o["level_id"]])}
            self.assertEqual({label: n for label, n in left.items() if n}, free[o["level_id"]])
            self.assertEqual(self.one("SELECT label FROM lines WHERE id = ?", *o["boxes"][0]), "فهم المنطوق")


class File(Case):
    def setUp(self):
        super().setUp()
        with self.db:
            self.db.execute("DELETE FROM orders")  # an old file has none, and gets none by itself

    def dump(self):
        return list(self.db.iterdump())

    def content(self):
        """The dump without the white space that a removed column leaves in the text of its table, in any order."""
        return sorted(re.sub(r"\s+\)", ")", line) for line in self.dump())

    def test_open_again_seeds_nothing_twice(self):
        with self.db:
            self.db.execute("DELETE FROM rooms WHERE id = (SELECT max(id) FROM rooms)")
        before = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(self.one("PRAGMA foreign_keys"), 1)

    def test_newer_file_is_refused(self):
        self.db.execute(f"PRAGMA user_version = {db.VERSION + 1}")
        self.assertRaises(db.Newer, db.connect)

    def test_file_of_version_1_opens_and_keeps_its_data(self):
        self.drop_rules()
        self.db.execute("DROP TABLE busy")  # of version 12
        for table in ("saved_sessions", "saved_links", "saved"):  # of version 10
            self.db.execute(f"DROP TABLE {table}")
        self.db.execute("ALTER TABLE lines DROP COLUMN morning")
        self.db.execute("ALTER TABLE subjects DROP COLUMN edge_rule")
        self.db.execute("ALTER TABLE kinds DROP COLUMN words")
        self.db.execute("ALTER TABLE kinds DROP COLUMN free_afternoon")
        self.db.execute("ALTER TABLE kinds DROP COLUMN no_holes")
        self.db.execute("DROP TRIGGER sessions_delete")
        self.db.execute("DROP TABLE moves")
        self.db.execute("DELETE FROM school WHERE key IN ('search_minutes', 'director')")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 1")
        lines = self.one("SELECT count(*) FROM lines")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.open()  # makes no second copy
        copy, = (db.path().parent / "copies").iterdir()
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(list(con.iterdump()), old)
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(self.one("SELECT count(*) FROM lines"), lines)
        self.assertEqual(self.one("SELECT count(*) FROM school WHERE key = 'solver_seconds'"), 0)
        self.assertEqual(self.one("SELECT value FROM school WHERE key = 'search_minutes'"), "10")
        self.assertEqual(self.one("SELECT value FROM school WHERE key = 'director'"), "")
        self.assertEqual(self.one("SELECT count(*) FROM kinds WHERE words <> ''"), 4)
        self.assertEqual(self.one("SELECT group_concat(id) FROM kinds WHERE free_afternoon = 'preferred'"), "1")
        self.assertEqual(self.one("SELECT group_concat(id) FROM kinds WHERE no_holes = 'preferred'"), "2,3,4")
        self.assertEqual(self.rules(), START)
        self.assertEqual(self.members(), [])  # version 1 knew no hard sessions

    def test_new_file_has_the_rules_of_today(self):
        self.assertEqual(self.rules(), START + INSPECTOR)
        self.assertGreater(len(self.members()), 10)
        self.assertEqual(self.one("SELECT count(*) FROM members JOIN lines n ON n.id = line_id WHERE n.subject_id > 2"), 0)
        self.assertEqual(self.one("""SELECT count(*) FROM members JOIN lines n ON n.id = line_id JOIN sets s ON s.id = set_id
                                     WHERE s.name = ? AND n.subject_id = 2 AND minutes < 60""", db.HARD), 0)
        self.assertEqual(self.one("SELECT group_concat(day_id) FROM rule_days"), "5")

    def test_file_of_version_16_has_the_same_tables_and_no_order(self):
        self.db.execute("""INSERT INTO sessions (group_id, line_id, day_id, start, minutes)
                           SELECT g.id, n.id, 1, 480, n.minutes FROM groups g JOIN lines n USING (level_id)""")
        # A school with a timetable has gone all the way.
        self.db.executemany("INSERT INTO looked VALUES (?)", [(stage,) for stage in db.LOOKED])
        self.db.execute("INSERT INTO ready_levels SELECT id FROM levels")
        self.db.commit()
        new = self.content()
        self.before_orders()
        self.db.commit()
        self.db.execute("PRAGMA user_version = 16")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(self.content(), new)
        self.assertEqual(self.orders(), [])
        copy, = (db.path().parent / "copies").iterdir()
        self.assertTrue(copy.name.endswith("-v16.db"))
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(list(con.iterdump()), old)

    def test_file_of_version_18_gets_the_minutes_of_a_search(self):
        new = self.content()
        self.db.execute("UPDATE school SET key = 'solver_seconds', value = '300' WHERE key = 'search_minutes'")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 18")
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("SELECT group_concat(value) FROM school WHERE key IN ('solver_seconds', 'search_minutes')"), "10")
        self.assertEqual(self.content(), new)

    def test_file_of_version_17_without_a_timetable_begins_the_way(self):
        self.db.execute("INSERT INTO looked VALUES ('rooms')")
        self.before_stages()
        self.db.commit()
        self.db.execute("PRAGMA user_version = 17")
        self.db.close()
        self.db = self.open()
        self.assertEqual((self.one("SELECT count(*) FROM looked"), self.one("SELECT count(*) FROM ready_levels")), (0, 0))

    def upgraded_from_14(self, *changes):
        """The school after these changes in version 0.4.0. Nothing else may differ, and there is a copy."""
        self.drop_rules()
        for sql in changes:
            self.db.execute(sql)
        self.db.commit()
        self.db.execute("PRAGMA user_version = 14")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        copy, = (db.path().parent / "copies").iterdir()
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(list(con.iterdump()), old)
        changed = re.compile("pairs|(TABLE|INTO) \"?(subjects|lines)\\b|'morning'")
        self.assertLessEqual({line for line in old if not changed.search(line)}, set(self.dump()))
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_file_of_version_14_has_the_same_tables(self):
        self.before_inspector()
        new = self.content()
        self.upgraded_from_14()
        self.assertEqual(self.content(), new)

    def test_file_of_version_15_keeps_his_last_changes(self):
        """The rows of version 15 were a copy that nothing kept up to date. His own rows stay."""
        self.old_rules()
        for sql in ("UPDATE subjects SET edge = 'preferred' WHERE id = 9", "UPDATE lines SET morning = id = 3",
                    "UPDATE pairs SET alternate = 'strict'", "UPDATE school SET value = 'off' WHERE key = 'morning'",
                    "INSERT INTO rules (type, mode, subject_a, choice) VALUES ('part', 'strict', 1, 'second')"):
            self.db.execute(sql)
        self.db.commit()
        self.db.execute("PRAGMA user_version = 15")
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(self.members(), [3])
        self.assertEqual(sorted(self.rules(), key=str), sorted([
            ("part", "off", db.HARD, None, "first"), ("part", "strict", 1, None, "second"),
            ("place", "preferred", 9, None, "either"), *START[2:4],
            START[4], ("not_next_day", "strict", 10, 11, "")], key=str))
        for table, columns in (("subjects", {"edge", "edge_rule"}), ("lines", {"morning"}), ("rules", {"copied"})):
            self.assertFalse(columns & {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")})
        self.assertEqual(self.one("SELECT count(*) FROM sqlite_master WHERE name LIKE 'pairs%'"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM school WHERE key = 'morning'"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM pragma_foreign_key_check"), 0)

    def test_file_of_version_14_with_changed_rules(self):
        self.upgraded_from_14(
            "UPDATE school SET value = 'strict' WHERE key = 'morning'",
            "UPDATE lines SET morning = id IN (3, 5)", "UPDATE lines SET level_id = NULL WHERE id = 5",
            "UPDATE subjects SET edge = 'off' WHERE id = 9", "UPDATE subjects SET edge = 'preferred' WHERE id = 10",
            "UPDATE subjects SET edge = 'off', edge_rule = 0 WHERE id = 11", "UPDATE subjects SET edge = 'strict' WHERE id = 3",
            "UPDATE pairs SET same_day = 'off'",
            "INSERT INTO pairs (subject_a, subject_b, same_day, alternate) VALUES (6, 7, 'preferred', 'off')")
        self.assertEqual(self.members(), [3])  # the line 5 is no longer in a level
        self.assertEqual(self.rules(), [
            ("part", "strict", db.HARD, None, "first"),
            ("place", "strict", 3, None, "either"), ("place", "off", 9, None, "either"), ("place", "preferred", 10, None, "either"),
            ("not_same_day", "off", 10, 11, ""), ("not_same_day", "preferred", 6, 7, ""),
            ("not_next_day", "preferred", 10, 11, ""), ("not_next_day", "off", 6, 7, "")])

    def test_a_subject_in_two_pairs_alternates_once(self):
        def alternate():
            return [rule[1:4] for rule in self.rules() if rule[0] == "not_next_day"]

        # All five levels have the subjects 1, 2, 3; the pair 10, 11 is there from the beginning.
        self.upgraded_from_14(
            "INSERT INTO pairs (subject_a, subject_b, alternate) VALUES (1, 2, 'preferred'), (2, 3, 'strict'), (1, 3, 'preferred')")
        self.assertEqual(alternate(), [("strict", 2, 3), ("preferred", 10, 11), ("preferred", 1, None)])

    def test_a_subject_in_two_pairs_of_other_levels_loses_no_rule(self):
        self.upgraded_from_14("DELETE FROM pairs", "DELETE FROM lines WHERE subject_id = 2 AND level_id <> 1",
                              "INSERT INTO pairs (subject_a, subject_b, alternate) VALUES (1, 2, 'strict'), (1, 3, 'strict')")
        self.assertEqual([rule[1:4] for rule in self.rules() if rule[0] == "not_next_day"], [("strict", 1, 2), ("strict", 1, 3)])

    def test_file_of_version_8_opens_and_keeps_its_data(self):
        self.db.execute("INSERT INTO kinds (name, homeroom) VALUES ('One group', 1), ('Several groups', 0)")
        self.before_inspector()
        new = self.content()
        self.drop_rules()
        self.db.execute("DROP TABLE busy")  # of version 12
        for table in ("saved_sessions", "saved_links", "saved"):  # of version 10
            self.db.execute(f"DROP TABLE {table}")
        self.db.execute("ALTER TABLE kinds DROP COLUMN no_holes")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 8")
        kinds = [tuple(row) for row in self.db.execute("SELECT * FROM kinds")]
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual([tuple(row)[:-1] for row in self.db.execute("SELECT * FROM kinds")], kinds)
        self.assertEqual([row["no_holes"] for row in self.db.execute("SELECT * FROM kinds ORDER BY id")],
                         ["off", "preferred", "preferred", "preferred", "off", "preferred"])
        self.assertEqual([line for line in self.content() if "kinds" not in line], [line for line in new if "kinds" not in line])

    def test_file_of_version_9_opens_and_keeps_its_data(self):
        def columns():
            return sorted(repr(tuple(row)) for pragma in ("table_info", "foreign_key_list") for row in self.db.execute(
                f"SELECT m.name, p.* FROM sqlite_master m, pragma_{pragma}(m.name) p"))

        new = columns()
        self.drop_rules()
        self.db.execute("DROP TABLE busy")  # of version 12
        for table in ("saved_sessions", "saved_links", "saved"):  # of version 10
            self.db.execute(f"DROP TABLE {table}")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 9")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(columns(), new)
        copy, = (db.path().parent / "copies").iterdir()
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(list(con.iterdump()), old)

    def test_file_of_version_11_opens_and_keeps_its_data(self):
        self.before_inspector()
        new = self.content()
        self.drop_rules()
        self.db.execute("DROP TABLE busy")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 11")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(self.content(), new)
        copy, = (db.path().parent / "copies").iterdir()
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(list(con.iterdump()), old)

    def test_file_of_version_12_opens_and_keeps_its_data(self):
        self.before_inspector()
        new = self.content()
        self.drop_rules()
        self.db.execute("DELETE FROM school WHERE key = 'morning'")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 12")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(self.content(), new)
        copy, = (db.path().parent / "copies").iterdir()
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(list(con.iterdump()), old)

    def test_file_of_version_13_opens_and_keeps_its_data(self):
        self.before_inspector()
        new = self.content()
        self.drop_rules()
        self.db.execute("DELETE FROM school WHERE key LIKE 'word_%'")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 13")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(self.content(), new)
        copy, = (db.path().parent / "copies").iterdir()
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(list(con.iterdump()), old)

    def test_no_upgrade_without_a_copy(self):
        self.db.execute("PRAGMA user_version = 2")
        self.db.close()
        (db.path().parent / "copies").write_text("a file in the place of the folder", encoding="utf-8")
        self.assertRaises(OSError, db.connect)
        with closing(sqlite3.connect(db.path())) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_failed_creation_leaves_no_half_school(self):
        self.db.close()
        db.path().unlink()
        with mock.patch.object(db, "_insert", side_effect=ZeroDivisionError):
            self.assertRaises(ZeroDivisionError, db.connect)
        self.db = self.open()
        self.assertEqual(self.one("SELECT count(*) FROM groups"), 24)


class Checks(Case):
    def test_modes(self):
        for table, column in (("kinds", "free_day"), ("kinds", "free_afternoon"), ("rules", "mode")):
            for mode in ("strict", "preferred", "off"):
                self.db.execute(f"UPDATE {table} SET {column} = ?", [mode])
            self.refused(f"UPDATE {table} SET {column} = 'maybe'")
        self.refused("UPDATE kinds SET no_holes = 'strict'")

    def test_times(self):
        add = "INSERT INTO blocks (level_id, shift_id, day_id, period, start, end) VALUES (1, 1, 3, 2, ?, ?)"
        self.refused(add, 800, 800)
        self.refused(add, 800, 700)
        self.refused(add, 1400, 1500)
        self.refused(add, 600, 700)  # overlaps the morning
        self.refused(add, 400, 1000)  # contains the morning
        self.db.execute(add, (675, 700))  # starts when the morning ends
        self.refused("UPDATE blocks SET start = 670 WHERE start = 675 AND day_id = 3 AND level_id = 1 AND shift_id = 1")
        self.db.execute("UPDATE blocks SET end = 710 WHERE start = 675 AND day_id = 3 AND level_id = 1 AND shift_id = 1")

    def test_rules(self):
        def add(type="place", mode="strict", a=1, b=None, choice="", **more):
            row = {"type": type, "mode": mode, "subject_a": a, "subject_b": b, "choice": choice} | more
            return f"INSERT INTO rules ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", *row.values()

        def taken(sql, *args):
            self.db.execute(sql, args)

        self.db.execute("INSERT INTO sets (id, name) VALUES (7, 'Set')")
        for type in ("together", "next", "not_same_day", "not_after"):
            taken(*add(type, b=2))
            self.refused(*add(type))  # without B
            self.refused(*add(type, b=2, set_b=7))
            self.refused(*add(type, b=1))  # about itself
            self.refused(*add(type, b=2, choice="first"))
        for type, choices in (("part", ("first", "second")), ("place", ("first", "last", "either")), ("days", ("",)), ("not_next_day", ("",))):
            for choice in choices:
                taken(*add(type, choice=choice))
            self.refused(*add(type, choice="middle"))
            if type != "not_next_day":
                self.refused(*add(type, choice=choices[0], b=2))
        self.refused(*add("part"))  # without a choice
        self.refused(*add("part", choice="last"))
        self.refused(*add("days", mode="maybe"))
        self.refused(*add("sometimes"))
        self.refused(*add("days", a=None))
        self.refused(*add("days", set_a=7))
        self.refused(*add("days", a=99))
        self.refused(*add("next", a=None, set_a=7, set_b=7))

    def test_days_and_levels_of_a_rule(self):
        add = "INSERT INTO rules (id, type, mode, subject_a, choice, all_levels) VALUES (?, ?, 'strict', 1, ?, ?)"
        self.db.executemany(add, [(101, "days", "", 1), (102, "place", "last", 0)])
        self.db.execute("INSERT INTO rule_days VALUES (101, 5)")
        self.db.execute("INSERT INTO rule_levels VALUES (102, 1)")
        self.refused("INSERT INTO rule_days VALUES (102, 5)")  # this type has no days
        self.refused("INSERT INTO rule_levels VALUES (101, 1)")  # for all levels
        self.refused("UPDATE rules SET type = 'not_next_day' WHERE id = 101")
        self.refused("UPDATE rules SET all_levels = 1 WHERE id = 102")
        self.db.execute("UPDATE rules SET mode = 'off'")
        self.refused("DELETE FROM days WHERE id = 5")

    def test_members(self):
        self.db.execute("INSERT INTO sets (id, name) VALUES (7, 'Set')")
        self.refused("INSERT INTO sets (name) VALUES ('Set')")
        self.refused("INSERT INTO sets (name) VALUES (' ')")
        self.db.execute("INSERT INTO members (set_id, subject_id) VALUES (7, 1)")
        self.db.execute("INSERT INTO members (set_id, line_id) VALUES (7, 1)")
        self.refused("INSERT INTO members (set_id, subject_id) VALUES (7, 1)")
        self.refused("INSERT INTO members (set_id, line_id) VALUES (7, 1)")
        self.refused("INSERT INTO members (set_id, subject_id, line_id) VALUES (7, 2, 2)")
        self.refused("INSERT INTO members (set_id) VALUES (7)")
        self.db.execute("INSERT INTO rules (type, mode, set_a) VALUES ('days', 'strict', 7)")
        self.db.execute("DELETE FROM sets WHERE id = 7")
        self.assertEqual(self.one("SELECT count(*) FROM rules WHERE type = 'days' AND mode = 'strict'"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM members WHERE set_id = 7"), 0)

    def test_link_needs_a_teacher_of_that_kind(self):
        sport, french = (r["id"] for r in self.db.execute("SELECT id FROM kinds WHERE NOT homeroom ORDER BY id LIMIT 2"))
        teacher = self.one("SELECT min(id) FROM teachers WHERE kind_id = ?", sport)
        add = "INSERT INTO links (group_id, kind_id, teacher_id) VALUES (5, ?, ?)"
        self.refused(add, french, teacher)
        self.db.execute(add, (sport, teacher))
        self.refused(add, sport, teacher)  # one teacher per group and kind


class Orders(Case):
    """The table "When the lines change" of sprint/rules.md. The lines a (4 sessions), b and c (1) of one subject."""

    def setUp(self):
        super().setUp()
        with self.db:
            self.db.execute("DELETE FROM orders")
        self.a, self.b, self.c = (self.db.execute("""INSERT INTO lines (level_id, subject_id, label, minutes, count)
            VALUES (1, 1, ?, 45, ?) RETURNING id""", row).fetchone()[0] for row in (("a", 4), ("b", 1), ("c", 1)))

    def test_refused(self):
        self.order("strict", ["day"], {self.a: 1}, {self.a: 2, self.b: 1})
        first, second = (row[0] for row in self.db.execute("SELECT id FROM boxes ORDER BY number"))
        add = "INSERT INTO cards VALUES (?, ?, ?)"
        self.refused(add, first, self.b, 1)  # its one session is in the second box
        self.db.execute("UPDATE cards SET count = 3 WHERE line_id = ? AND box_id = ?", (self.a, second))
        self.refused("UPDATE cards SET count = 4 WHERE line_id = ? AND box_id = ?", self.a, second)
        self.refused("UPDATE cards SET count = 0 WHERE line_id = ? AND box_id = ?", self.a, second)
        self.refused("UPDATE cards SET line_id = ? WHERE line_id = ?", self.c, self.b)
        other_level = self.one("SELECT min(id) FROM lines WHERE level_id = 2 AND subject_id = 1")
        other_subject = self.one("SELECT min(id) FROM lines WHERE level_id = 1 AND subject_id = 2")
        for line in (other_level, other_subject, 9999):
            self.refused(add, first, line, 1)
        self.refused("INSERT INTO orders (level_id, subject_id, mode) VALUES (1, 1, 'off')")  # a second one
        self.refused("INSERT INTO orders (level_id, subject_id, mode) VALUES (1, 2, 'maybe')")
        self.refused("INSERT INTO boxes (order_id, number) SELECT id, 1 FROM orders")
        self.refused("UPDATE boxes SET arrow = 'soon'")

    def after(self, sql, *args):
        self.db.execute(sql, args)
        return [(boxes, arrows) for *_, boxes, arrows in self.orders()]

    def test_other_count(self):
        a, b, c = self.a, self.b, self.c
        self.order("strict", ["day", "next", "next"], {a: 1, b: 1}, {a: 1}, {c: 1}, {a: 1})
        fewer = "UPDATE lines SET count = ? WHERE id = ?"
        whole = [([{a: 1, b: 1}, {a: 1}, {c: 1}, {a: 1}], ["day", "next", "next"])]
        self.assertEqual(self.after(fewer, 5, a), whole)
        self.assertEqual(self.after(fewer, 3, a), whole)  # the free ones go first
        self.assertEqual(self.after(fewer, 2, a), [([{a: 1, b: 1}, {a: 1}, {c: 1}], ["day", "next"])])
        self.assertEqual(self.after(fewer, 1, a), [([{a: 1, b: 1}, {c: 1}], ["any"])])  # the numbers close up
        self.assertEqual(self.one("SELECT group_concat(number) FROM (SELECT number FROM boxes ORDER BY number)"), "1,2")

    def test_many_sessions_less_at_once(self):
        a, b = self.a, self.b
        self.order("strict", ["day", "next"], {a: 2}, {b: 1}, {a: 2})
        self.assertEqual(self.after("UPDATE lines SET count = 3 WHERE id = ?", a), [([{a: 2}, {b: 1}, {a: 1}], ["day", "next"])])
        self.assertEqual(self.after("UPDATE lines SET count = 1 WHERE id = ?", a), [([{a: 1}, {b: 1}], ["day"])])

    def test_name_and_length_change_nothing(self):
        self.order("strict", ["day"], {self.a: 1}, {self.b: 1})
        before = self.orders()
        self.db.execute("UPDATE lines SET label = 'x', minutes = 30, level_id = 1, subject_id = 1 WHERE id = ?", (self.a,))
        self.assertEqual(self.orders(), before)

    def test_removed_line_or_another_subject(self):
        for sql in ("DELETE FROM lines WHERE id = ?", "UPDATE lines SET subject_id = 2 WHERE id = ?", "UPDATE lines SET level_id = NULL WHERE id = ?"):
            with self.subTest(sql):
                self.db.commit()
                self.order("strict", ["next", "next"], {self.a: 1}, {self.b: 1}, {self.c: 1})
                self.db.execute("BEGIN")
                self.assertEqual(self.after(sql, self.b), [([{self.a: 1}, {self.c: 1}], ["any"])])
                self.assertEqual(self.after(sql, self.a), [([{self.c: 1}], [])])
                self.assertEqual(self.after(sql, self.c), [])
                self.assertEqual([self.one(f"SELECT count(*) FROM {table}") for table in ("orders", "boxes", "cards")], [0, 0, 0])
                self.db.rollback()
                with self.db:
                    self.db.execute("DELETE FROM orders")
                self.assertEqual(self.one("SELECT count(*) FROM cards"), 0)

    def test_removed_level(self):
        self.order("strict", ["next"], {self.a: 1}, {self.b: 1})
        other = self.one("SELECT min(id) FROM lines WHERE level_id = 2 AND subject_id = 1")
        self.order("off", [], {other: 1}, level=2)
        self.db.execute("DELETE FROM groups WHERE level_id = 1")
        self.db.execute("DELETE FROM levels WHERE id = 1")
        self.assertEqual(self.orders(), [(2, 1, "off", [{other: 1}], [])])
        self.assertEqual(self.one("SELECT count(*) FROM cards"), 1)


class Deletes(Case):
    def test_in_use_is_refused(self):
        self.refused("DELETE FROM levels WHERE id = 1")
        self.refused("DELETE FROM shifts WHERE id = 1")
        for subject in self.db.execute("SELECT id FROM subjects").fetchall():
            self.refused("DELETE FROM subjects WHERE id = ?", subject["id"])
        for kind in self.db.execute("SELECT id FROM kinds").fetchall():
            self.refused("DELETE FROM kinds WHERE id = ?", kind["id"])
        self.refused("DELETE FROM teachers WHERE id = (SELECT min(teacher_id) FROM links)")

    def test_group_takes_its_links_and_sessions(self):
        self.db.execute("""INSERT INTO sessions (group_id, line_id, day_id, start, minutes)
                           SELECT g.id, n.id, 1, 480, n.minutes FROM groups g JOIN lines n USING (level_id)""")
        self.db.execute("DELETE FROM groups WHERE id = 5")
        for table in ("links", "sessions"):
            self.assertEqual(self.one(f"SELECT count(*) FROM {table} WHERE group_id = 5"), 0)
            self.assertGreater(self.one(f"SELECT count(*) FROM {table}"), 0)

    def test_level_without_groups_takes_its_lines_and_times(self):
        self.db.execute("DELETE FROM groups WHERE level_id = 1")
        self.db.execute("DELETE FROM levels WHERE id = 1")
        for table in ("lines", "blocks"):
            self.assertEqual(self.one(f"SELECT count(*) FROM {table} WHERE level_id = 1"), 0)


if __name__ == "__main__":
    unittest.main()
