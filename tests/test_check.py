from ecole import api, db
from ecole.check import TYPES, School, check, empty_minutes, empty_time, kept, longest_day
from ecole.generate import sentence
from tests.test_db import Case

# A small school that shares nothing with the starting values: 3 study days with other names, 50-minute sessions,
# a break after two of them, one level with two languages and one with one.
CALC, READ, MUSIC, GREEK, LATIN = 1, 2, 3, 4, 5
PLACE, SAME_DAY, NEXT_DAY = 1, 2, 3  # the ids of its rules
TINY = {
    "days": [{"id": 1, "name": "Uno", "pos": 1}, {"id": 2, "name": "Due", "pos": 2}, {"id": 3, "name": "Tre", "pos": 3},
             {"id": 4, "name": "Festa", "pos": 0, "active": 0}],
    "kinds": [{"id": 1, "name": "Home", "homeroom": 1, "free_day": "off"}]
             + [{"id": k, "name": f"Kind {k}", "homeroom": 0, "free_day": "strict"} for k in (3, 4, 5)],
    "subjects": [
        {"id": id, "name": name, "short": name, "color": "#ffffff", "kind_id": kind, "max_per_day": most}
        for id, name, kind, most in (
            (CALC, "Calc", 1, 2), (READ, "Read", 1, 2), (MUSIC, "Music", 3, 1),
            (GREEK, "Greek", 4, 1), (LATIN, "Latin", 5, 1))],
    "rules": [{"id": PLACE, "type": "place", "mode": "strict", "subject_a": MUSIC, "choice": "either"},
              {"id": SAME_DAY, "type": "not_same_day", "mode": "strict", "subject_a": GREEK, "subject_b": LATIN},
              {"id": NEXT_DAY, "type": "not_next_day", "mode": "strict", "subject_a": GREEK, "subject_b": LATIN}],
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
            for table in ("school", "sessions", "members", "rule_days", "sets", "cards", "boxes", "orders", *TINY):
                # The words of the printed sheets and the name stay: every school has them.
                self.db.execute(f"DELETE FROM {table}" + " WHERE key NOT LIKE 'word_%' AND key <> 'name'" * (table == "school"))
            for table, rows in TINY.items():
                for row in rows:
                    db._insert(self.db, table, row)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def change(self, *statements):
        with self.db:
            for sql in statements:
                self.assertGreater(self.db.execute(sql).rowcount, 0, sql)

    def hard(self, mode, *lines):
        """These lines are the hard sessions: in the first period of the day. Returns the id of the rule."""
        with self.db:
            for line in lines:
                api.set_hard(self.db, line, 1)
            return self.db.execute("""INSERT INTO rules (type, mode, set_a, choice) SELECT 'part', ?, id, 'first' FROM sets
                                      WHERE name = ? RETURNING id""", (mode, db.HARD)).fetchone()[0]

    A, B, C, D = 101, 102, 103, 104

    def four_lines(self):
        """Calc of Red has the lines A to D: 8 sessions, 3 on a day at most."""
        self.change("UPDATE kinds SET free_day = 'off'", "UPDATE subjects SET max_per_day = 3 WHERE id = 1",
                    "UPDATE lines SET count = 1 WHERE level_id = 1 AND subject_id <> 1", "DELETE FROM lines WHERE id = 11")
        for id in (self.A, self.B, self.C, self.D):
            self.change(f"INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES ({id}, 1, 1, '{id}', 50, 2)")

    def by_hand(self):
        with self.db:
            for group, level, times, week in ((1, 1, EARLY, RED), (2, 1, LATE, RED), (3, 2, EARLY, BLUE)):
                for day, subjects in enumerate(week, 1):
                    for start, subject in zip(times, subjects):
                        self.db.execute("""INSERT INTO sessions (group_id, line_id, day_id, start, minutes)
                                           VALUES (?, ?, ?, ?, 50)""", (group, level * 10 + subject, day, start))

    def add(self, type, mode, a, b=None, choice="", level=None):
        with self.db:
            row = self.db.execute("""INSERT INTO rules (type, mode, subject_a, subject_b, choice, all_levels)
                                     VALUES (?, ?, ?, ?, ?, ?) RETURNING id""", (
                type, mode, a, b if type in ("together", "next", "not_same_day", "not_next_day", "not_after") else None,
                choice, level is None)).fetchone()[0]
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

    def test_place(self):
        self.swap(1, 3, 610, 3, 660)
        self.modes("rules", "mode", f"id = {PLACE}", ("place", "Red A", "Teacher 30", "Tre", 610))

    def test_the_end_is_the_period_not_the_break(self):
        self.swap(1, 3, 550, 3, 660)
        self.broken(("place", "Red A", "Teacher 30", "Tre", 550))
        self.change("UPDATE blocks SET period = 2 WHERE start = 610")
        self.broken()

    def test_same_day(self):
        self.change(f"DELETE FROM rules WHERE id = {NEXT_DAY}")
        self.swap(1, 2, 500, 3, 550)  # Latin to day 3
        self.modes("rules", "mode", f"id = {SAME_DAY}", ("not_same_day", "Red A", "Teacher 50", "Tre", 550))

    def test_not_next_day(self):
        self.change(f"DELETE FROM rules WHERE id = {SAME_DAY}", "UPDATE kinds SET free_day = 'off' WHERE id = 4")
        self.swap(1, 1, 500, 2, 610)  # Greek on days 2 and 3
        self.modes("rules", "mode", f"id = {NEXT_DAY}", ("not_next_day", "Red A", "Teacher 40", "Tre", 500))

    def test_free_day(self):
        self.change(f"DELETE FROM rules WHERE id <> {PLACE}")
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
        self.change("DELETE FROM rules")

    def rule(self, type, mode="strict", a=CALC, b=READ, choice="", level=None):
        with self.db:
            self.db.execute("DELETE FROM rules")
            self.add(type, mode, a, b, choice, level)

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

    def test_a_level_without_b(self):
        self.change("DELETE FROM lines WHERE id = 22")
        self.rule("not_same_day")
        self.week(3, ("CGGG", "GGGG", "GGGG"))
        self.assertEqual((self.found(), [*kept(self.db, []).values()]), ([], [(0, 0)]))
        self.rule("not_next_day")  # needs no B
        self.week(3, ("CGGG", "CGGG", "GGGG"))
        self.assertEqual([(b.day, b.start) for b in self.found()], [("Due", 500)])

    def test_side_by_side_at_an_end(self):
        def says(week, calc, music):
            """The broken rules: Calc last, Music first or last."""
            with self.db:
                self.db.execute("DELETE FROM rules")
            self.add("place", calc, CALC, choice="last")
            self.add("place", music, MUSIC, choice="either")
            self.week(1, ("GGGG", "GGGG", week))
            return [b.detail for b in check(self.db) if b.rule == "place"]

        self.assertEqual(says("GGCM", "preferred", "strict"), [])
        self.assertEqual(says("MGGC", "preferred", "strict"), [])
        self.assertEqual(says("GGMC", "preferred", "strict"), ["Music"])  # strict never leans on preferred
        self.assertEqual(says("GCGM", "preferred", "strict"), ["Calc"])
        self.assertEqual(says("GGCM", "strict", "preferred"), ["Calc"])
        self.assertEqual(says("GGCM", "preferred", "off"), ["Calc"])
        self.assertEqual(says("GGMC", "strict", "strict"), [])

    def test_sets(self):
        """A set of a whole subject and one line; a session in A and in B is only in A."""
        self.change("INSERT INTO sets VALUES (1, 'One'), (2, 'Two')",
                    "INSERT INTO members (set_id, subject_id, line_id) VALUES (1, 1, NULL), (1, NULL, 12), (2, 2, NULL), (2, 3, NULL)",
                    "INSERT INTO rules (type, mode, set_a, set_b) VALUES ('not_same_day', 'preferred', 1, 2)")
        self.week(1, ("CRGG", "RGMG", "CCGG"))
        self.assertEqual([(b.day, b.start, b.detail) for b in self.found()], [("Due", 610, "One")])
        self.assertEqual(sentence(self.found()[0]), "Red A: يوم Due. القاعدة: «One» و«Two»: لا تجتمع حصصهما في نفس اليوم.")
        self.week(3, ("CRGG", "GGGG", "GGGG"))  # line 12 is of the other level
        self.assertEqual([(b.day, b.start) for b in self.found()], [("Uno", 550)])


class InTheWeek(Tiny):
    """The order in the week, by the examples of sprint/rules.md. The lines A to D are of one subject, o is of another."""
    LINES = {"A": 101, "B": 102, "C": 103, "D": 104, "o": 105}

    def setUp(self):
        super().setUp()
        self.change("DELETE FROM rules", "UPDATE days SET pos = 4, active = 1 WHERE id = 4", "DELETE FROM blocks WHERE level_id = 1",
                    """INSERT INTO blocks (level_id, shift_id, day_id, period, start, end)
                       SELECT 1, 1, d.id, p.period, p.start, p.start + 300 FROM days d,
                       (SELECT 1 AS period, 500 AS start UNION SELECT 2, 900) p""")
        for letter, id in self.LINES.items():
            self.change(f"""INSERT INTO lines (id, level_id, subject_id, label, minutes, count)
                            VALUES ({id}, 1, {MUSIC if letter == "o" else CALC}, '{letter}', 50, 9)""")

    def week(self, days):
        """The days with , between them, in a day | is the noon pause and / a break."""
        self.db.commit()
        with self.db:
            self.db.execute("DELETE FROM sessions")
            for day, text in enumerate(days.split(","), 1):
                start = 500
                for letter in text.split():
                    if letter in self.LINES:
                        self.db.execute("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (1, ?, ?, ?, 50)",
                                        (self.LINES[letter], day, start))
                    start = 900 if letter == "|" else start + (10 if letter == "/" else 50)

    def put(self, arrows, *boxes, mode="strict", free=""):
        """boxes: letters. The lines get as many sessions as are in the boxes and in free."""
        with self.db:
            self.db.execute("DELETE FROM orders")
            for letter in "ABCD":
                n = "".join(boxes).count(letter) + free.count(letter)
                self.db.execute("UPDATE lines SET count = ? WHERE id = ?", (max(n, 1), self.LINES[letter]))
        return self.order(mode, arrows, *({self.LINES[c]: box.count(c) for c in box} for box in boxes))

    def out(self, days):
        """What is broken: (name, day, start)."""
        self.week(days)
        found = [b for b in check(self.db) if b.rule == "order"]
        cards = self.one("SELECT sum(count) FROM cards")
        self.assertEqual(kept(self.db, found), {("order", self.one("SELECT id FROM orders")): (cards - len(found), cards)})
        return [(b.detail, b.day, b.start) for b in found]

    def test_any_time_later(self):
        self.put(["any"], "A", "B")
        self.assertEqual(self.out("A o | B"), [])
        self.assertEqual(self.out("A, o, B"), [])
        self.assertEqual(self.out("B o, A"), [("A", "Due", 500)])

    def test_same_day(self):
        self.put(["day"], "A", "B")
        self.assertEqual(self.out("A o | B"), [])
        self.assertEqual(self.out("A o, B"), [("B", "Due", 500)])

    def test_directly_after(self):
        self.put(["next"], "A", "B")
        self.assertEqual(self.out("o A B"), [])
        self.assertEqual(self.out("o A / B"), [])
        self.assertEqual(self.out("A o B"), [("B", "Uno", 600)])
        self.assertEqual(self.out("A | B"), [("B", "Uno", 900)])
        self.assertEqual(len(self.out("B A")), 1)

    def test_an_arrow_is_only_about_two_sessions(self):
        self.put(["next"], "A", "BC")
        self.assertEqual(self.out("A B, C"), [])

    def test_four_boxes(self):
        self.put(["any"] * 3, "AB", "C", "DD", "DA")
        self.assertEqual(self.out("B A, C D, D, A D"), [])
        self.assertEqual(self.out("C B A, D D, A D"), [("C", "Uno", 500)])

    def test_one_is_counted_once(self):
        self.put(["next", "next"], "A", "B", "C")
        self.assertEqual(self.out("A o B o C"), [("B", "Uno", 600)])
        self.put(["any"] * 3, "AB", "C", "DD", "D")
        self.assertEqual(self.out("B C, D D, D A"), [("A", "Tre", 550)])  # not all that it stands behind

    def test_free_sessions(self):
        self.put(["next"], "A", "B", free="A")
        self.assertEqual(self.out("A, A B"), [])  # the one that suits best is in the box
        self.assertEqual(self.out("A B, A"), [])
        self.assertEqual(self.out("A, B, A"), [("B", "Due", 500)])
        self.put(["next"], "A", "B", free="C")
        self.assertEqual(self.out("A C B"), [("B", "Uno", 600)])  # a free one between them

    def test_one_box_is_always_kept(self):
        self.put([], "ABC")
        self.assertEqual(self.out("C, o B, A"), [])

    def test_modes(self):
        for mode in ("strict", "preferred"):
            self.put(["any"], "A", "B", mode=mode)
            self.week("B, A")
            self.assertEqual([(b.mode, b.group, b.teacher) for b in check(self.db) if b.rule == "order"], [(mode, "Red A", "Teacher 1")])
        self.put(["any"], "A", "B", mode="off")
        self.assertEqual(kept(self.db, check(self.db)), {})
        self.assertNotIn("order", {b.rule for b in check(self.db)})

    def test_sentences_name_both_sessions(self):
        def says(arrow, days):
            self.put([arrow], "A", "B")
            self.week(days)
            [found] = [b for b in check(self.db) if b.rule == "order"]
            return sentence(found)

        self.assertEqual(says("any", "B, A"), "Red A: A يوم Due على 8:20. القاعدة: حصة «A» تأتي قبل حصة «B» (يوم Uno على 8:20) في ترتيب الأسبوع.")
        self.assertEqual(says("day", "A, B"), "Red A: B يوم Due على 8:20. القاعدة: حصة «B» تأتي في نفس يوم حصة «A» (يوم Uno على 8:20).")
        self.assertEqual(says("next", "A o B"),
                         "Red A: B يوم Uno على 10:00. القاعدة: حصة «B» تأتي مباشرة بعد حصة «A» (يوم Uno على 8:20) في نفس الفترة.")
        self.put(["any", "any"], "A", "B", "C")
        self.week("C, A, B")
        self.assertIn("حصة «C» تأتي بعد حصة «B» (يوم Tre على 8:20)", sentence(next(b for b in check(self.db) if b.rule == "order")))

    def test_missing_sessions_are_not_out_of_order(self):
        self.put(["any"], "AA", "B")
        self.week("A")
        found = check(self.db)
        self.assertNotIn("order", {b.rule for b in found})
        self.assertEqual([*kept(self.db, found).values()], [(1, 1)])
