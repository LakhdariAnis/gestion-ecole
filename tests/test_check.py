from ecole import db
from ecole.check import TYPES, School, check, empty_minutes, empty_time, kept, longest_day
from ecole.generate import sentence
from tests.test_db import Case

# A small school that shares nothing with the starting values: 3 study days with other names, 50-minute sessions,
# a break after two of them, one level with two languages and one with one.
CALC, READ, MUSIC, GREEK, LATIN = 1, 2, 3, 4, 5
TINY = {
    "days": [{"id": 1, "name": "Uno", "pos": 1}, {"id": 2, "name": "Due", "pos": 2}, {"id": 3, "name": "Tre", "pos": 3},
             {"id": 4, "name": "Festa", "pos": 0, "active": 0}],
    "kinds": [{"id": 1, "name": "Home", "homeroom": 1, "free_day": "off"}]
             + [{"id": k, "name": f"Kind {k}", "homeroom": 0, "free_day": "strict"} for k in (3, 4, 5)],
    "subjects": [
        {"id": id, "name": name, "short": name, "color": "#ffffff", "kind_id": kind, "edge": edge, "max_per_day": most}
        for id, name, kind, edge, most in (
            (CALC, "Calc", 1, "off", 2), (READ, "Read", 1, "off", 2), (MUSIC, "Music", 3, "strict", 1),
            (GREEK, "Greek", 4, "off", 1), (LATIN, "Latin", 5, "off", 1))],
    "pairs": [{"id": 1, "subject_a": GREEK, "subject_b": LATIN, "same_day": "strict", "alternate": "strict"}],
    "levels": [{"id": 1, "name": "Red", "pos": 1}, {"id": 2, "name": "Blue", "pos": 2}],
    "lines": [
        {"id": level * 10 + subject, "level_id": level, "subject_id": subject, "minutes": 50, "count": count}
        for level, subject, count in ((1, CALC, 4), (1, READ, 4), (1, MUSIC, 1), (1, GREEK, 2), (1, LATIN, 1),
                                      (2, CALC, 5), (2, READ, 5), (2, MUSIC, 1), (2, LATIN, 1))],
    "shifts": [{"id": 1, "name": "Early", "pos": 1}, {"id": 2, "name": "Late", "pos": 2}],
    "blocks": [{"level_id": [1, 2], "shift_id": shift, "day_id": [1, 2, 3], "period": 1, "start": start, "end": start + 100}
               for shift, start in ((1, 500), (1, 610), (2, 800), (2, 910))],
    "rooms": [{"id": 1, "name": "Room 1"}, {"id": 2, "name": "Room 2"}],
    "groups": [{"id": 1, "level_id": 1, "name": "A", "shift_id": 1, "room_id": 1},
               {"id": 2, "level_id": 1, "name": "B", "shift_id": 2, "room_id": 1},
               {"id": 3, "level_id": 2, "name": "A", "shift_id": 1, "room_id": 2}],
    "teachers": [{"id": n, "name": f"Teacher {n}", "kind_id": 1} for n in (1, 2, 3)]
                + [{"id": kind * 10, "name": f"Teacher {kind * 10}", "kind_id": kind} for kind in (3, 4, 5)],
    "links": [{"group_id": n, "kind_id": 1, "teacher_id": n} for n in (1, 2, 3)]
             + [{"group_id": [1, 2, 3], "kind_id": 3, "teacher_id": 30}, {"group_id": [1, 2], "kind_id": 4, "teacher_id": 40},
                {"group_id": [1, 2, 3], "kind_id": 5, "teacher_id": 50}],
}
# A right timetable, made by hand: the subjects of each day.
RED = ((GREEK, CALC, READ, CALC), (LATIN, CALC, READ, READ), (GREEK, CALC, READ, MUSIC))
BLUE = ((MUSIC, CALC, READ, READ), (READ, CALC, READ, CALC), (CALC, CALC, READ, LATIN))
EARLY, LATE = (500, 550, 610, 660), (800, 850, 910, 960)


class Tiny(Case):
    def setUp(self):
        super().setUp()
        self.db.execute("PRAGMA foreign_keys = OFF")
        with self.db:
            for table in ("school", "sessions", "members", "rules", "sets", *TINY):
                # The words of the printed sheets stay: every school has them.
                self.db.execute(f"DELETE FROM {table}" + " WHERE key NOT LIKE 'word_%'" * (table == "school"))
            for table, rows in TINY.items():
                for row in rows:
                    db._insert(self.db, table, row)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def change(self, *statements):
        with self.db:
            for sql in statements:
                self.assertGreater(self.db.execute(sql).rowcount, 0, sql)

    def by_hand(self):
        with self.db:
            for group, level, times, week in ((1, 1, EARLY, RED), (2, 1, LATE, RED), (3, 2, EARLY, BLUE)):
                for day, subjects in enumerate(week, 1):
                    for start, subject in zip(times, subjects):
                        self.db.execute("""INSERT INTO sessions (group_id, line_id, day_id, start, minutes)
                                           VALUES (?, ?, ?, ?, 50)""", (group, level * 10 + subject, day, start))

    def add(self, type, mode, a, b=None, choice="", level=None, copied=0):
        with self.db:
            row = self.db.execute("""INSERT INTO rules (type, mode, subject_a, subject_b, choice, all_levels, copied)
                                     VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id""", (
                type, mode, a, b if type in ("together", "next", "not_same_day", "not_next_day", "not_after") else None,
                choice, level is None, copied)).fetchone()[0]
            if level:
                self.db.execute("INSERT INTO rule_levels VALUES (?, ?)", (row, level))
            if type == "days":
                self.db.execute("INSERT INTO rule_days VALUES (?, 3)", (row,))
        return row


class Check(Tiny):
    def setUp(self):
        super().setUp()
        self.by_hand()

    def broken(self, *expected):
        """The rules that are broken, each as (rule, group, teacher, day, start)."""
        self.assertEqual(sorted((b.rule, b.group, b.teacher, b.day, b.start or 0) for b in check(self.db)),
                         sorted(expected))

    def swap(self, group, day, start, day2, start2):
        """Two sessions of a group change places."""
        a, b = (self.one("SELECT id FROM sessions WHERE group_id = ? AND day_id = ? AND start = ?", group, d, s)
                for d, s in ((day, start), (day2, start2)))
        with self.db:
            self.db.execute("UPDATE sessions SET day_id = ?, start = ? WHERE id = ?", (day2, start2, a))
            self.db.execute("UPDATE sessions SET day_id = ?, start = ? WHERE id = ?", (day, start, b))

    def test_right(self):
        self.broken()

    def test_empty_time_and_count(self):
        self.change("DELETE FROM sessions WHERE group_id = 1 AND day_id = 1 AND start = 550")
        self.broken(("empty", "Red A", "", "Uno", 550), ("count", "Red A", "", "", 0))
        self.assertIn("Calc: 3 / 4", [b.detail for b in check(self.db)])

    def test_no_timetable_at_all(self):
        self.change("DELETE FROM sessions")
        self.assertEqual({(b.rule, b.group) for b in check(self.db)},
                         {(rule, group) for rule in ("empty", "count") for group in ("Red A", "Red B", "Blue A")})

    def test_double_time(self):
        self.change("UPDATE sessions SET start = 500 WHERE group_id = 3 AND day_id = 2 AND start = 550")
        self.broken(("empty", "Blue A", "", "Due", 550), ("group_twice", "Blue A", "", "Due", 500),
                    ("teacher_twice", "Blue A", "Teacher 3", "Due", 500), ("room_twice", "Blue A", "", "Due", 500))

    def test_outside_the_times(self):
        self.change("UPDATE sessions SET start = 560 WHERE group_id = 3 AND day_id = 2 AND start = 550")  # in the break
        self.broken(("empty", "Blue A", "", "Due", 550), ("outside", "Blue A", "", "Due", 560))
        self.change("UPDATE sessions SET start = 550, day_id = 4 WHERE group_id = 3 AND day_id = 2 AND start = 560")
        self.broken(("empty", "Blue A", "", "Due", 550), ("outside", "Blue A", "", "Festa", 550))

    def test_length(self):
        self.change("UPDATE sessions SET minutes = 40 WHERE group_id = 3 AND day_id = 2 AND start = 660")
        self.broken(("empty", "Blue A", "", "Due", 700), ("length", "Blue A", "", "Due", 660))

    def test_session_of_another_level(self):
        self.change("UPDATE sessions SET line_id = 21 WHERE group_id = 1 AND day_id = 1 AND start = 550")
        self.broken(("count", "Red A", "", "", 0), ("count", "Red A", "", "", 0))

    def test_teacher_in_two_places(self):
        self.swap(3, 3, 660, 2, 500)  # Latin of Blue A while Red A has it
        self.broken(("teacher_twice", "Red A + Blue A", "Teacher 50", "Due", 500))

    def test_room_used_twice(self):
        self.change("UPDATE groups SET room_id = 1 WHERE id = 3", "DELETE FROM sessions WHERE group_id = 3 AND start <> 500",
                    "DELETE FROM sessions WHERE group_id = 3 AND day_id <> 1")
        rooms = [b for b in check(self.db) if b.rule == "room_twice"]
        self.assertEqual([(b.group, b.day, b.start, b.detail) for b in rooms], [("Red A + Blue A", "Uno", 500, "Room 1")])

    def test_room_of_a_group_without_a_timetable(self):
        self.change("INSERT INTO levels (id, name, pos, has_timetable) VALUES (3, 'Small', 3, 0)",
                    "INSERT INTO blocks (level_id, shift_id, day_id, period, start, end) VALUES (3, 1, 3, 1, 700, 750)",
                    "INSERT INTO groups (id, level_id, name, shift_id, room_id) VALUES (4, 3, 'A', 1, 2)")
        self.broken(("room_twice", "Blue A + Small A", "", "Tre", 700))
        self.change("UPDATE blocks SET start = 710 WHERE level_id = 3")
        self.broken()

    def test_nobody_and_nowhere(self):
        self.change("DELETE FROM links WHERE group_id = 1 AND kind_id = 5", "UPDATE groups SET room_id = NULL WHERE id = 2")
        self.broken(("no_teacher", "Red A", "", "", 0), ("no_room", "Red B", "", "", 0))

    def test_too_many_on_a_day(self):
        self.swap(3, 1, 550, 3, 610)  # Calc of day 1 against Read of day 3
        self.broken(("max_per_day", "Blue A", "Teacher 3", "Uno", 660), ("max_per_day", "Blue A", "Teacher 3", "Tre", 610))

    def modes(self, table, column, where, *expected):
        """The rule is reported with its mode, and not at all when it is off."""
        for mode in ("strict", "preferred", "off"):
            with self.subTest(mode=mode):
                self.change(f"UPDATE {table} SET {column} = '{mode}' WHERE {where}")
                self.assertTrue(all(b.mode == mode for b in check(self.db)))
                self.broken(*(expected if mode != "off" else ()))

    def test_edge(self):
        self.swap(1, 3, 610, 3, 660)
        self.modes("subjects", "edge", "id = 3", ("edge", "Red A", "Teacher 30", "Tre", 610))

    def test_edge_is_the_period_not_the_break(self):
        self.swap(1, 3, 550, 3, 660)
        self.broken(("edge", "Red A", "Teacher 30", "Tre", 550))
        self.change("UPDATE blocks SET period = 2 WHERE start = 610")
        self.broken()

    def test_same_day(self):
        self.change("UPDATE pairs SET alternate = 'off'")
        self.swap(1, 2, 500, 3, 550)  # Latin to day 3
        self.modes("pairs", "same_day", "id = 1", ("same_day", "Red A", "Teacher 50", "Tre", 550))

    def test_alternate(self):
        self.change("UPDATE pairs SET same_day = 'off'", "UPDATE kinds SET free_day = 'off' WHERE id = 4")
        self.swap(1, 1, 500, 2, 610)  # Greek on days 2 and 3
        self.modes("pairs", "alternate", "id = 1", ("alternate", "Red A", "Teacher 40", "Tre", 500))

    def test_free_day(self):
        self.change("UPDATE pairs SET same_day = 'off', alternate = 'off'")
        self.swap(1, 1, 500, 2, 610)  # Greek teacher: days 2 and 3 here, 1 and 3 in the other group
        self.modes("kinds", "free_day", "id = 4", ("free_day", "", "Teacher 40", "", 0))

    def test_empty_time(self):
        self.assertEqual(empty_time(self.db), [])
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id > 1")
        # Music: Red A until 710 and Red B from 960. Greek: two days, 550 to 800. Latin: 550 to 800, one session on day 3.
        self.assertEqual(empty_time(self.db), [("Teacher 40", 500), ("Teacher 30", 250), ("Teacher 50", 250)])
        self.assertEqual(check(self.db), [])  # it is counted, it is no broken rule
        # Two sessions at once, one inside the other, and side by side.
        self.assertEqual(empty_minutes([(1, 60, 200, ""), (1, 90, 120, ""), (1, 230, 300, ""), (1, 300, 330, ""), (2, 0, 9, "")], (0, 0)), 30)
        self.assertEqual(longest_day([(1, 60, 200, ""), (2, 0, 100, ""), (2, 300, 350, "")]), 150)

    def test_the_noon_is_no_empty_time(self):
        self.assertEqual(School(self.db).noon, (0, 0))  # one period a day
        self.change("UPDATE blocks SET period = 2 WHERE start = 910")
        self.assertEqual(School(self.db).noon, (900, 910))
        day = [(1, 500, 550, ""), (1, 800, 900, "")]
        self.assertEqual(empty_minutes(day, (600, 700)), 150)
        self.assertEqual(empty_minutes(day, (500, 580)), 220)  # only what is really free of it
        self.assertEqual(empty_minutes(day, (850, 900)), 250)

    def test_free_afternoon(self):
        # The afternoon begins at 910, like most second periods: the group of the late shift is there every day.
        self.change("UPDATE blocks SET period = 2 WHERE start = 910",
                    "UPDATE blocks SET period = 2 WHERE start = 610 AND day_id = 1")
        self.modes("kinds", "free_afternoon", "id = 1", ("free_afternoon", "", "Teacher 2", "", 0))
        self.change("UPDATE kinds SET free_afternoon = 'strict' WHERE id = 1",
                    "DELETE FROM sessions WHERE group_id = 2 AND day_id = 2 AND start >= 910")
        self.assertNotIn("free_afternoon", {b.rule for b in check(self.db)})

    def test_busy(self):
        def busy(start, end, mode="strict"):
            self.change(f"INSERT INTO busy (teacher_id, day_id, start, end, mode) VALUES (40, 1, {start}, {end}, '{mode}')")

        busy(450, 500), busy(550, 660)  # Greek of Red A is from 500 to 550: only side by side
        self.assertNotIn(("Red A", 500), [(b.group, b.start) for b in check(self.db)])
        self.change("DELETE FROM busy")
        busy(540, 560, "preferred")
        [found] = check(self.db)
        self.assertEqual((found.rule, found.mode, found.group, found.teacher, found.day, found.start),
                         ("busy", "preferred", "Red A", "Teacher 40", "Uno", 500))
        busy(500, 510)  # two times of one session: once, the strict one
        self.assertEqual([(b.rule, b.mode) for b in check(self.db)], [("busy", "strict")])

    def test_chosen_free_day(self):
        self.change("UPDATE teachers SET free_day_id = 2 WHERE id = 40")
        self.broken()
        self.change("UPDATE teachers SET free_day_id = 1 WHERE id = 40")
        self.modes("kinds", "free_day", "id = 4", ("free_day", "", "Teacher 40", "Uno", 0))


FIRST, SECOND, REST, OTHER = "C", "R", "G", "M"  # Calc is A, Read is B
LETTERS = {FIRST: CALC, SECOND: READ, REST: LATIN, OTHER: MUSIC}
# Days 1 and 2 have a noon after two sessions, day 3 has one period with a break there.
# (type, choice, a week that keeps the rule, one that breaks it, where: (day, number of the session), how often it counts there)
CASES = (
    ("together", "", ("CGRG", "CCRR", "CGGG"), ("RGCG", "CRRG", "RGGG"), ((1, 0), (2, 2), (3, 0)), 4),
    ("next", "", ("GCGG", "CRCR", "GCRG"), ("GCRG", "RCGG", "CGRR"), ((1, 2), (2, 0), (3, 2), (3, 3)), 4),
    ("not_same_day", "", ("CCGG", "RGGR", "CGGG"), ("CGGR", "GGGG", "RCGG"), ((1, 3), (3, 1)), 3),
    ("not_next_day", "", ("CGGC", "RGGG", "CGGG"), ("CRGG", "GCGG", "GGRG"), ((2, 1),), 4),
    ("part", "first", ("CCGG", "GCGG", "GGGC"), ("GGCG", "CGGC", "CGGG"), ((1, 2), (2, 3)), 4),
    ("part", "second", ("GGCC", "GGGC", "GGGG"), ("CGGG", "GGCG", "GGGC"), ((1, 0), (3, 3)), 3),
    ("place", "first", ("CGCG", "CCGG", "CCGG"), ("GCGG", "CGGC", "GGCG"), ((1, 1), (2, 3), (3, 2)), 4),
    ("place", "last", ("GCGC", "GGCC", "GGCC"), ("CGGG", "GCGG", "GCGG"), ((1, 0), (3, 1)), 3),
    ("place", "either", ("CGGC", "GCCG", "CGGC"), ("GGGG", "GGGG", "GCCG"), ((3, 1), (3, 2)), 2),
    ("not_after", "", ("RCRG", "GCGR", "RRCC"), ("CRGG", "GGGG", "CGRR"), ((1, 1), (3, 2), (3, 3)), 3),
    ("days", "", ("RRGG", "RGGG", "CGCG"), ("CGGC", "GGGG", "CGGG"), ((1, 0), (1, 3)), 3),
)


class Rows(Tiny):
    """The rules of the table rules, by the examples of sprint/rules.md."""

    def setUp(self):
        super().setUp()
        self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910) AND day_id < 3")
        self.change("UPDATE subjects SET edge = 'off'")

    def rule(self, type, mode="strict", a=CALC, b=READ, choice="", level=None, copied=0):
        with self.db:
            self.db.execute("DELETE FROM rules")
            self.add(type, mode, a, b, choice, level, copied)

    def week(self, group, days):
        level, times = {1: (1, EARLY), 2: (1, LATE), 3: (2, EARLY)}[group]
        with self.db:
            self.db.execute("DELETE FROM sessions")
            for day, letters in enumerate(days, 1):
                for start, letter in zip(times, letters, strict=True):
                    self.db.execute("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (?, ?, ?, ?, 50)",
                                    (group, level * 10 + LETTERS[letter], day, start))

    def found(self):
        return [b for b in check(self.db) if b.row]

    def test_each_type(self):
        self.assertEqual({case[0] for case in CASES}, set(TYPES))
        for type, choice, good, bad, places, every in CASES:
            for group, title, times in ((1, "Red A", EARLY), (2, "Red B", LATE)):  # first and second shift
                for mode in ("strict", "preferred", "off"):
                    with self.subTest(type=type, choice=choice, group=title, mode=mode):
                        self.rule(type, mode, choice=choice)
                        self.week(group, good)
                        self.assertEqual(self.found(), [])
                        self.week(group, bad)
                        found = self.found()
                        if mode == "off":
                            self.assertEqual((found, kept(self.db, found)), ([], {}))
                            continue
                        row = self.one("SELECT id FROM rules")
                        names = ["Uno", "Due", "Tre"]
                        self.assertEqual(sorted((names.index(b.day) + 1, b.start) for b in found),
                                         [(day, times[n]) for day, n in places])
                        self.assertEqual({(b.rule, b.mode, b.group, b.row) for b in found}, {(type, mode, title, row)})
                        self.assertEqual(kept(self.db, check(self.db)), {row: (every - len(places), every)})
                        for b in found:
                            self.assertIn(b.detail, ("Calc", "Read"))
                            self.assertTrue(sentence(b).startswith("Red"))
                            self.assertIn(b.day, sentence(b))

    def test_one_level_only(self):
        for type, choice, _, bad, places, _ in CASES:
            with self.subTest(type=type, choice=choice):
                self.rule(type, choice=choice, level=2)
                self.week(1, bad)
                self.assertEqual(self.found(), [])
                self.week(3, bad)
                self.assertEqual({b.group for b in self.found()}, {"Blue A"})
                self.assertEqual(len(self.found()), len(places))
                self.change("DELETE FROM rule_levels")  # he removed the level
                self.assertEqual(self.found(), [])

    def test_a_copied_row_is_not_counted_beside_its_old_column(self):
        self.change("UPDATE subjects SET edge = 'strict' WHERE id = 1")
        self.rule("place", choice="either", copied=1)
        self.week(1, ("GGGG", "GGGG", "GCGG"))
        self.assertEqual([(b.rule, b.row) for b in check(self.db) if b.rule in ("edge", "place")], [("edge", None)])
        self.assertEqual(kept(self.db, check(self.db)), {})

    def test_a_level_without_b(self):
        self.change("DELETE FROM lines WHERE id = 22")
        self.rule("not_same_day")
        self.week(3, ("CGGG", "GGGG", "GGGG"))
        self.assertEqual((self.found(), [*kept(self.db, []).values()]), ([], [(0, 0)]))
        self.rule("not_next_day")  # needs no B
        self.week(3, ("CGGG", "CGGG", "GGGG"))
        self.assertEqual([(b.day, b.start) for b in self.found()], [("Due", 500)])

    def test_side_by_side_at_an_end(self):
        def says(week, calc, music, old=False):
            """The broken rules: Calc last, Music first or last."""
            with self.db:
                self.db.execute("DELETE FROM rules")
                self.db.execute("UPDATE subjects SET edge = ? WHERE id = ?", (music if old else "off", MUSIC))
            self.add("place", calc, CALC, choice="last")
            if not old:
                self.add("place", music, MUSIC, choice="either")
            self.week(1, ("GGGG", "GGGG", week))
            return [b.detail for b in check(self.db) if b.rule in ("place", "edge")]

        for old in (False, True):  # until step 405 the rule of Music may be the old column
            with self.subTest(old=old):
                self.assertEqual(says("GGCM", "preferred", "strict", old), [])
                self.assertEqual(says("MGGC", "preferred", "strict", old), [])
                self.assertEqual(says("GGMC", "preferred", "strict", old), ["Music"])  # strict never leans on preferred
                self.assertEqual(says("GCGM", "preferred", "strict", old), ["Calc"])
                self.assertEqual(says("GGCM", "strict", "preferred", old), ["Calc"])
                self.assertEqual(says("GGCM", "preferred", "off", old), ["Calc"])
        self.assertEqual(says("GGMC", "strict", "strict"), [])

    def test_sets(self):
        """A set of a whole subject and one line; a session in A and in B is only in A."""
        self.change("INSERT INTO sets VALUES (1, 'One'), (2, 'Two')",
                    "INSERT INTO members (set_id, subject_id, line_id) VALUES (1, 1, NULL), (1, NULL, 12), (2, 2, NULL), (2, 3, NULL)",
                    "INSERT INTO rules (type, mode, set_a, set_b) VALUES ('not_same_day', 'preferred', 1, 2)")
        self.week(1, ("CRGG", "RGMG", "CCGG"))
        self.assertEqual([(b.day, b.start, b.detail, b.other) for b in self.found()], [("Due", 610, "One", "Two")])
        self.assertEqual(sentence(self.found()[0]), "Red A: «One» و«Two» في نفس اليوم (Due).")
        self.week(3, ("CRGG", "GGGG", "GGGG"))  # line 12 is of the other level
        self.assertEqual([(b.day, b.start) for b in self.found()], [("Uno", 550)])
