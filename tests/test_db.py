import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest import mock

from ecole import db

YEARS = ["السنة الأولى", "السنة الثانية", "السنة الثالثة", "السنة الرابعة", "السنة الخامسة"]
MINUTES = [21 * 60, 21 * 60, 21 * 60, 22 * 60 + 30, 22 * 60 + 30]
SESSIONS = [29, 30, 29, 32, 30]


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


class File(Case):
    def dump(self):
        return list(self.db.iterdump())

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
        self.db.execute("DELETE FROM school WHERE key IN ('solver_seconds', 'director')")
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
        self.assertEqual(self.one("SELECT count(*) FROM lines WHERE morning = 0"), lines)
        self.assertEqual(self.one("SELECT value FROM school WHERE key = 'solver_seconds'"), "60")
        self.assertEqual(self.one("SELECT value FROM school WHERE key = 'director'"), "")
        self.assertEqual(self.one("SELECT group_concat(edge) FROM subjects WHERE edge_rule"), "strict,strict,strict")
        self.assertEqual(self.one("SELECT count(*) FROM kinds WHERE words <> ''"), 4)
        self.assertEqual(self.one("SELECT group_concat(id) FROM kinds WHERE free_afternoon = 'preferred'"), "1")
        self.assertEqual(self.one("SELECT group_concat(id) FROM kinds WHERE no_holes = 'preferred'"), "2,3,4")

    def test_file_of_version_8_opens_and_keeps_its_data(self):
        self.db.execute("INSERT INTO kinds (name, homeroom) VALUES ('One group', 1), ('Several groups', 0)")
        new = self.dump()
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
        self.assertEqual([line for line in self.dump() if "kinds" not in line], [line for line in new if "kinds" not in line])

    def test_file_of_version_9_opens_and_keeps_its_data(self):
        def columns():
            return sorted(repr(tuple(row)) for pragma in ("table_info", "foreign_key_list") for row in self.db.execute(
                f"SELECT m.name, p.* FROM sqlite_master m, pragma_{pragma}(m.name) p"))

        new = columns()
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
        new = self.dump()
        self.db.execute("DROP TABLE busy")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 11")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(sorted(self.dump()), sorted(new))
        copy, = (db.path().parent / "copies").iterdir()
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(list(con.iterdump()), old)

    def test_file_of_version_12_opens_and_keeps_its_data(self):
        new = self.dump()
        self.db.execute("DELETE FROM school WHERE key = 'morning'")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 12")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(sorted(self.dump()), sorted(new))
        copy, = (db.path().parent / "copies").iterdir()
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(list(con.iterdump()), old)

    def test_file_of_version_13_opens_and_keeps_its_data(self):
        new = self.dump()
        self.db.execute("DELETE FROM school WHERE key LIKE 'word_%'")
        self.db.commit()
        self.db.execute("PRAGMA user_version = 13")
        old = self.dump()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(sorted(self.dump()), sorted(new))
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
        for table, column in (("kinds", "free_day"), ("kinds", "free_afternoon"), ("subjects", "edge"), ("pairs", "same_day"), ("pairs", "alternate")):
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

    def test_a_pair_exists_once(self):
        self.refused("INSERT INTO pairs (subject_a, subject_b) SELECT subject_b, subject_a FROM pairs")

    def test_link_needs_a_teacher_of_that_kind(self):
        sport, french = (r["id"] for r in self.db.execute("SELECT id FROM kinds WHERE NOT homeroom ORDER BY id LIMIT 2"))
        teacher = self.one("SELECT min(id) FROM teachers WHERE kind_id = ?", sport)
        add = "INSERT INTO links (group_id, kind_id, teacher_id) VALUES (5, ?, ?)"
        self.refused(add, french, teacher)
        self.db.execute(add, (sport, teacher))
        self.refused(add, sport, teacher)  # one teacher per group and kind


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
