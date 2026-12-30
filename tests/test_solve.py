import json
import random
import subprocess
import sys
from collections import Counter, defaultdict
from unittest import mock

from ecole import assign, reasons, solve
from ecole.check import TYPES, School, check, empty_time, longest_day, uses_of_teachers
from ecole.generate import moved, places
from tests.test_check import CALC, EARLY, GREEK, LATIN, MUSIC, NEXT_DAY, PLACE, READ, SAME_DAY, Tiny
from tests.test_db import Case


class SolveCase(Tiny):
    def solve(self, **options):
        """Make and save a timetable; return the number of preferred rules that are not kept."""
        data = solve.read(self.db)
        sessions, cost = solve.Run(data, **options).timetable()
        solve.save(self.db, data, sessions)
        return cost

    def stops(self, reason, **options):
        with self.assertRaises(solve.Stopped) as caught:
            self.solve(**options)
        self.assertEqual(caught.exception.reason, reason)
        return str(caught.exception)

    def rows(self):
        return [tuple(r) for r in self.db.execute("SELECT * FROM sessions ORDER BY id")]

    def broken(self):
        return Counter((b.rule, b.mode) for b in check(self.db))

    def count(self, level, subject, count):
        self.change(f"UPDATE lines SET count = {count} WHERE id = {level * 10 + subject}")

    def again(self, **options):
        """A run that keeps the old places; return the number of moved sessions."""
        old = places(self.db)
        self.solve(old=old, **options)
        self.assertNotIn("strict", {mode for _, mode in self.broken()})
        return len(moved(old, places(self.db)))


class Solve(SolveCase):
    def test_other_school(self):
        self.assertEqual(solve.School(solve.read(self.db)).step, 10)
        for seed in (1, 2, 3):
            self.assertEqual(self.solve(seed=seed), 0)
            self.assertEqual(self.broken(), {})
            self.assertEqual(self.one("SELECT count(*) FROM sessions"), 36)

    def test_level_without_timetable_is_skipped(self):
        self.change("UPDATE levels SET has_timetable = 0 WHERE id = 2")
        self.solve()
        self.assertEqual(self.one("SELECT count(*) FROM sessions WHERE group_id = 3"), 0)
        self.assertEqual(self.broken(), {})

    def modes(self, table, column, where, rule):
        """The school cannot keep the rule: strict finds nothing, preferred breaks it, off ignores it."""
        def mode(value):
            self.change(f"UPDATE {table} SET {column} = '{value}' WHERE {where}")

        mode("strict")
        self.stops("impossible")
        mode("preferred")
        cost = self.solve()
        self.assertGreater(cost, 0)
        self.assertEqual(self.broken(), {(rule, "preferred"): cost})
        mode("off")
        self.assertEqual(self.solve(), 0)
        self.assertEqual(self.broken(), {})

    def test_same_day(self):
        self.change(f"DELETE FROM rules WHERE id = {NEXT_DAY}")
        self.count(1, LATIN, 2)
        self.count(1, CALC, 3)
        self.modes("rules", "mode", f"id = {SAME_DAY}", "not_same_day")

    def test_not_next_day(self):
        self.change(f"DELETE FROM rules WHERE id = {SAME_DAY}", "UPDATE kinds SET free_day = 'off'")
        self.count(1, GREEK, 3)
        self.count(1, CALC, 3)
        self.modes("rules", "mode", f"id = {NEXT_DAY}", "not_next_day")

    def test_free_day(self):
        self.change(f"DELETE FROM rules WHERE id <> {PLACE}")
        self.count(1, GREEK, 3)
        self.count(1, CALC, 3)
        self.modes("kinds", "free_day", "id = 4", "free_day")

    def test_free_afternoon(self):
        self.change("UPDATE blocks SET period = 2 WHERE shift_id = 2")
        # In the second shift the afternoon begins with the day: only others could give the whole day.
        self.modes("kinds", "free_afternoon", "id = 1", "free_afternoon")

    def test_free_afternoon_is_made_with_the_sessions_of_others(self):
        # The late blocks of each day are the afternoon: Music and a language can fill one.
        self.change("UPDATE blocks SET period = 2 WHERE start = 610", "UPDATE groups SET shift_id = 1",
                    "UPDATE kinds SET free_afternoon = 'strict' WHERE id = 1", "DELETE FROM groups WHERE id > 1")
        self.assertEqual(self.solve(), 0)
        self.assertEqual(self.broken(), {})
        self.assertTrue(self.db.execute("""SELECT day_id FROM sessions JOIN lines n ON n.id = line_id
            WHERE start >= 610 GROUP BY day_id HAVING min(subject_id) >= 3""").fetchall())

    def test_chosen_free_day_is_kept(self):
        for day in (1, 2, 3):
            self.change(f"UPDATE teachers SET free_day_id = {day} WHERE id = 30")
            self.solve()
            self.assertEqual(self.broken(), {})
            self.assertEqual(self.one("""SELECT count(*) FROM sessions JOIN lines n ON n.id = line_id
                                         WHERE subject_id = 3 AND day_id = ?""", day), 0)
        self.change("UPDATE teachers SET free_day_id = 1 WHERE id = 40")  # Greek needs days 1 and 3
        self.stops("impossible")

    def busy(self, teacher, day, start=0, end=1440, mode="strict"):
        self.change(f"INSERT INTO busy (teacher_id, day_id, start, end, mode) VALUES ({teacher}, {day}, {start}, {end}, '{mode}')")

    def test_busy_times_of_a_shared_teacher(self):
        self.busy(30, 1)
        self.assertEqual(self.solve(), 0)
        self.assertEqual(self.broken(), {})
        self.assertEqual(self.one("""SELECT count(*) FROM sessions JOIN lines n ON n.id = line_id
                                     WHERE subject_id = ? AND day_id = 1""", MUSIC), 0)
        self.busy(30, 2), self.busy(30, 3)
        self.stops("impossible")
        self.change("UPDATE busy SET mode = 'preferred'")
        self.assertEqual(self.solve(), 3)  # the three sessions of Music
        self.assertEqual(self.broken(), {("busy", "preferred"): 3})

    def test_busy_time_of_the_teacher_of_one_group_is_filled_by_others(self):
        self.busy(1, 1, 500, 550)
        for seed in (1, 2, 3):
            self.assertEqual(self.solve(seed=seed), 0)
            self.assertEqual(self.broken(), {})
            self.assertGreater(self.one("""SELECT subject_id FROM sessions JOIN lines n ON n.id = line_id
                                           WHERE group_id = 1 AND day_id = 1 AND start = 500"""), READ)
        self.busy(1, 1, 550, 710)  # the whole day: others have only two sessions for it
        self.stops("impossible")
        self.change("UPDATE busy SET mode = 'preferred'")
        cost = self.solve()
        self.assertGreater(cost, 0)
        self.assertEqual(self.broken(), {("busy", "preferred"): cost})

    def test_locked_session_in_a_busy_time(self):
        self.by_hand()
        self.change("UPDATE sessions SET locked = 1 WHERE group_id = 1 AND day_id = 1 AND start = 550")
        self.busy(1, 1, 550, 600)
        self.assertIn("Red A", self.stops("locked"))

    def morning(self, mode):
        self.change(f"UPDATE rules SET mode = '{mode}' WHERE type = 'part'")

    def hard_school(self):
        # The second block of each day is a second period. Calc of both levels is hard: 4 and 5 sessions, 6 places.
        self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910)", "UPDATE subjects SET max_per_day = 4")
        self.hard("strict", 11, 21)

    def late(self):
        return self.one("SELECT count(*) FROM sessions JOIN members USING (line_id) WHERE start IN (610, 660, 910, 960)")

    def test_hard_sessions_strict_preferred_off(self):
        self.hard_school()
        for seed in (1, 2, 3):
            self.assertEqual(self.solve(seed=seed), 0)
            self.assertEqual(self.late(), 0)
            self.assertEqual(self.broken(), {})
        self.morning("preferred")
        self.assertEqual(self.solve(), 0)
        self.assertEqual(self.late(), 0)
        self.assertEqual(self.broken(), {})
        # A locked session in the second period: strict refuses it, off lets it be and says nothing.
        self.change("DELETE FROM sessions")
        self.by_hand()
        self.change("UPDATE sessions SET locked = 1 WHERE group_id = 1 AND day_id = 1 AND start = 660")
        self.morning("strict")
        self.assertIn("Red A", self.stops("locked"))
        self.morning("off")
        self.assertEqual(self.solve(), 0)
        self.assertEqual(self.broken(), {})

    def test_too_many_hard_sessions(self):
        self.hard_school()
        self.change("INSERT INTO members (set_id, subject_id) SELECT id, 2 FROM sets")  # 8 hard sessions of Red, 10 of Blue, 6 places
        self.morning("preferred")
        self.assertEqual(self.solve(), 2 * 2 + 4)
        self.assertEqual(self.broken(), {("part", "preferred"): 8})
        self.assertEqual([r for r in reasons.find(self.db) if r.level == "stop"], [])
        self.morning("strict")
        found = [r.sentence for r in reasons.find(self.db) if r.level == "stop"]
        self.assertEqual([s.split(":")[0] for s in found], ["Red", "Blue"])
        self.stops("impossible")

    def test_locked_sessions_stay(self):
        self.by_hand()
        self.change("UPDATE sessions SET locked = 1 WHERE group_id = 1 AND day_id = 3 OR id % 5 = 0")
        locked = [r for r in self.rows() if r[-1]]
        self.assertGreater(len(locked), 8)
        for seed in (1, 2):
            self.solve(seed=seed)
            self.assertEqual([r for r in self.rows() if r[-1]], locked)
            self.assertEqual(self.broken(), {})

    def test_locked_session_that_cannot_stay(self):
        self.by_hand()
        for change in ("start = 560",  # leaves a hole
                       "start = 550, line_id = 13",  # music in the middle
                       "line_id = 22",  # of another level
                       "minutes = 40"):
            with self.subTest(change=change):
                self.change(f"UPDATE sessions SET {change}, locked = 1 WHERE group_id = 1 AND day_id = 1 AND start = 550")
                before = self.rows()
                self.assertIn("Red A", self.stops("locked"))
                self.assertEqual(self.rows(), before)
                self.change("DELETE FROM sessions")
                self.by_hand()

    def test_too_many_locked_ends_soon(self):
        self.by_hand()
        self.change("UPDATE lines SET count = 3 WHERE id = 22", "UPDATE lines SET count = 7 WHERE id = 21",
                    "UPDATE subjects SET max_per_day = 3", "UPDATE sessions SET locked = 1 WHERE line_id = 22")
        self.assertIn("Blue A", self.stops("impossible", seconds=20))

    def test_missing_links(self):
        self.by_hand()
        before = self.rows()
        self.change("DELETE FROM links WHERE group_id = 3 AND kind_id = 5")
        self.assertIn("Kind 5: Blue A", self.stops("links"))
        self.assertEqual(self.rows(), before)

    def test_nothing_to_do(self):
        self.change("UPDATE levels SET has_timetable = 0")
        self.stops("nothing")

    def test_hours_that_do_not_fill_the_times(self):
        self.count(2, READ, 4)
        self.assertIn("Blue A: 550 minutes of sessions, but 600", self.stops("hours"))

    def test_time_is_up(self):
        self.stops("time", seconds=0.0001)

    def test_best_full_timetable_when_time_is_up(self):
        """A search that is cut while it looks for a better one gives the full one it has."""
        self.change(f"DELETE FROM rules WHERE id = {SAME_DAY}",
                    f"UPDATE rules SET mode = 'preferred' WHERE id = {NEXT_DAY}", "UPDATE kinds SET free_day = 'off'")
        self.count(1, GREEK, 3)
        self.count(1, CALC, 3)
        real, searches = solve.Run.search, []

        def cut(run, m, seconds, use):
            searches.append(m)
            return solve.cp_model.UNKNOWN if len(searches) > 1 else real(run, m, seconds, use)

        with mock.patch.object(solve.Run, "search", cut):
            cost = self.solve()
        self.assertEqual(len(searches), 3)  # the early start, the rules, then the days
        self.assertEqual(self.broken(), {("not_next_day", "preferred"): cost})

    def test_quiet_ends_the_search(self):
        """Without a better timetable for so long, however long it has searched. It is proven only when it is."""
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id > 1", "UPDATE rules SET mode = 'preferred'")
        data, real = solve.read(self.db), solve.Run.search
        run = solve.Run(data, quiet=600)
        run.timetable()
        self.assertTrue(run.proven)
        goals = []

        def slow(run, m, seconds, use, fixed=False):  # as a big school: no search comes to its end
            goals.append(seconds)
            real(run, m, seconds, use, fixed)
            solve.time.sleep(max(0, min(seconds, run.left())))
            return solve.cp_model.FEASIBLE

        with mock.patch.object(solve.Run, "search", slow), mock.patch.object(solve.Run, "left", lambda run: run.newest + run.quiet - solve.time.monotonic()):
            run = solve.Run(data, quiet=1)
            began = solve.time.monotonic()
            run.timetable()
        self.assertFalse(run.proven)
        self.assertLess(solve.time.monotonic() - began, 10)
        self.assertGreaterEqual(goals.count(0.5), 2)  # the rules, then the days of the teachers

    def test_goes_on_from_a_timetable(self):
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id > 1")
        data, found = solve.read(self.db), []
        begin, _ = solve.Run(data, quiet=600).timetable()
        run = solve.Run(data, quiet=600, begin=begin, report=lambda phase, best, **more: found.append((phase, more.get("sessions"))))
        run.timetable()
        self.assertEqual([phase for phase, _ in found], ["shared", "better"])  # nothing is better than the best
        self.assertEqual(sorted(found[-1][1]), sorted(begin))
        self.assertTrue(run.proven)

    def no_holes(self, **options):
        """Make a timetable with the rule; return what was reported: [(rules, minutes of empty time)]."""
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id > 1")
        data, found = solve.read(self.db), []

        def report(phase, best, sessions=None, empty=None):
            if sessions:
                found.append((best, empty))
                solve.save(self.db, data, sessions)  # each of them is a whole timetable
                self.assertEqual(sum(minutes for _, minutes in empty_time(self.db)), empty)
                self.assertEqual({mode for _, mode in self.broken()} - {"preferred"}, set())

        run = solve.Run(data, report=report, **options)
        _, cost = run.timetable()
        self.assertEqual(cost, found[-1][0])
        self.assertTrue(run.proven)
        return found

    def test_no_holes(self):
        # Red A and Red B are at school at other times of the day: only some sessions can follow each other.
        least = {self.no_holes(seed=seed, threads=2)[-1] for seed in (1, 2, 3)}
        self.assertEqual(len(least), 1, least)
        self.change("INSERT INTO rooms (id, name) VALUES (3, 'Room 3')", "UPDATE groups SET shift_id = 1, room_id = id")
        # Music has three groups, two days, and only the times 500 and 660: one day has both, with 110 minutes between.
        self.assertEqual(self.no_holes(threads=2)[-1], (0, 110))
        self.change(f"DELETE FROM rules WHERE id = {PLACE}")
        self.assertEqual(self.no_holes(threads=2)[-1], (0, 0))

    def days(self, teacher):
        """Minutes of work of a teacher on each day."""
        school, found = School(self.db), Counter()
        for id, group in school.groups.items():
            for t, (day, start, end, _) in uses_of_teachers(school, group, school.sessions[id]):
                if t == teacher:
                    found[day] += end - start
        return sorted(found.values())

    def test_hours_are_spread_over_the_days(self):
        self.change("UPDATE kinds SET free_day = 'off' WHERE id = 3", "UPDATE groups SET shift_id = 1",
                    "INSERT INTO rooms (id, name) VALUES (3, 'Room 3')", "UPDATE groups SET room_id = id")
        self.no_holes(threads=2)
        self.assertEqual(self.days(30), [50, 50, 50])

    def test_same_noon_as_the_checker(self):
        self.assertFalse(solve.School(solve.read(self.db)).noon)  # one period a day
        self.change("UPDATE blocks SET period = 2 WHERE start = 910")
        noon = solve.School(solve.read(self.db)).noon
        self.assertEqual((noon.start, noon.stop), School(self.db).noon)
        self.no_holes(threads=2)  # compares the empty time of both

    def test_rules_come_before_holes(self):
        self.change(f"DELETE FROM rules WHERE id = {SAME_DAY}",
                    f"UPDATE rules SET mode = 'preferred' WHERE id = {NEXT_DAY}", "UPDATE kinds SET free_day = 'off'")
        self.count(1, GREEK, 3)
        self.count(1, CALC, 3)
        cost = self.solve()
        self.assertGreater(cost, 0)
        self.assertEqual(self.no_holes(threads=2)[-1][0], cost)

    def test_better_one_that_cannot_be_filled(self):
        """It is forbidden, and the search goes on to the same end."""
        wanted, real, calls = self.no_holes(threads=2)[-1], solve.Run._fill, []

        def fill(run, shared, values):
            calls.append(values)
            if len(calls) != 2:
                return real(run, shared, values)
            x = shared.x[1]
            return None, [[~v for v in x.values() if values[v.index]]]

        with mock.patch.object(solve.Run, "_fill", fill):
            self.assertEqual(self.no_holes(threads=2)[-1], wanted)
        self.assertGreater(len(calls), 2)

    def test_nothing_changed_nothing_moves(self):
        self.by_hand()
        before = sorted(places(self.db))
        for seed in (1, 2, 3):
            self.assertEqual(self.again(seed=seed, threads=2), 0)
            self.assertEqual(sorted(places(self.db)), before)

    def test_few_sessions_move(self):
        self.by_hand()
        self.change("UPDATE teachers SET free_day_id = 1 WHERE id = 30")  # one session is on this day, or none
        there = self.one("SELECT count(*) FROM sessions JOIN lines n ON n.id = line_id WHERE subject_id = 3 AND day_id = 1")
        self.assertGreater(there, 0)
        moves = self.again(threads=2)
        self.assertGreaterEqual(moves, 2 * there)  # another one takes each place
        self.assertLess(moves, 18)  # of 36

    def test_old_sessions_that_cannot_stay_count_as_moved(self):
        self.by_hand()
        old = places(self.db)
        # Another line for the same subject: the old one is gone, its places are free.
        self.change("INSERT INTO lines (id, level_id, subject_id, minutes, count) SELECT 99, level_id, subject_id, minutes, count"
                    " FROM lines WHERE id = 22", "UPDATE lines SET level_id = NULL WHERE id = 22")
        n = sum(s[1] == 22 for s in old)
        self.assertEqual(self.again(threads=2), n)

    def test_rules_come_before_old_places(self):
        self.change("UPDATE rules SET mode = 'off'")
        self.by_hand()
        self.solve()
        self.change("UPDATE rules SET mode = 'preferred'")
        self.again(threads=2)
        self.assertEqual(self.broken(), {})

    def test_changed_school_is_not_overwritten(self):
        self.by_hand()
        data = solve.read(self.db)
        sessions, _ = solve.Run(data).timetable()
        self.change("UPDATE sessions SET locked = 1 WHERE id = 1")
        before = self.rows()
        with self.assertRaises(solve.Stopped):
            solve.save(self.db, data, sessions)
        self.assertEqual(self.rows(), before)

    def test_failed_save_changes_nothing(self):
        self.by_hand()
        before, data = self.rows(), solve.read(self.db)
        sessions, _ = solve.Run(data).timetable()
        with self.assertRaises(Exception):
            solve.save(self.db, data, [*sessions, (1, 999, 1, 500, 50)])  # the last one has no line
        self.assertEqual(self.rows(), before)

    def test_killed_run_changes_nothing(self):
        self.by_hand()
        before = self.rows()
        # Killed in the middle of the save, after the old sessions are deleted and some new ones are written.
        code = """if True:
            import os
            from ecole import db, solve
            def sessions():
                yield 1, 11, 1, 500, 50
                os.kill(os.getpid(), 9) if os.name == "posix" else os._exit(9)
            con = db.connect()
            solve.save(con, solve.read(con), sessions())"""
        self.assertNotEqual(subprocess.run([sys.executable, "-c", code]).returncode, 0)
        self.assertEqual(self.rows(), before)
        # Killed while it searches.
        run = subprocess.Popen([sys.executable, "-m", "ecole.solve"], stdout=subprocess.PIPE)
        self.assertEqual(json.loads(run.stdout.readline())["phase"], "shared")
        run.kill()
        run.communicate()
        self.assertEqual(self.rows(), before)

    def test_command(self):
        done = subprocess.run([sys.executable, "-m", "ecole.solve", "--threads", "1", "--seconds", "20", "--seed", "5"],
                              capture_output=True, encoding="utf-8", check=True)
        events = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([e["phase"] for e in events], ["shared", "groups", "better", "save", "done"])
        self.assertTrue(all({"best", "seconds"} <= e.keys() for e in events))
        self.assertEqual((events[-1]["best"], events[-1]["groups"]), (0, 3))
        self.assertEqual(self.broken(), {})
        self.change("DELETE FROM links WHERE group_id = 3")
        stopped = subprocess.run([sys.executable, "-m", "ecole.solve"], capture_output=True, encoding="utf-8")
        self.assertEqual((stopped.returncode, json.loads(stopped.stdout)["reason"]), (1, "links"))


# Greek is A, Latin is B: each has a teacher for several groups. Red A and Red B have both, Blue A has no Greek.
# Calc and Read are the others. OTHERS below puts other subjects in their places.
# (type, choice, (sessions of Greek, of Latin) that fit, that do not fit, how many are then broken in each group,
#  strict rules that make it impossible: (type, A, B))
SHARED = (
    ("together", "", (2, 2), (1, 2), 1, ()),
    ("next", "", (2, 2), (1, 2), 1, ()),
    ("not_same_day", "", (2, 1), (2, 2), 1, ()),
    ("not_next_day", "", (2, 1), (3, 1), 2, ()),
    ("part", "first", (3, 1), (7, 1), 1, ()),
    ("part", "second", (3, 1), (7, 1), 1, ()),
    ("place", "first", (3, 3), (2, 1), 2, (("next", CALC, GREEK),)),
    ("place", "last", (3, 3), (1, 1), 1, (("next", GREEK, READ),)),
    ("place", "either", (3, 3), (1, 1), 1, (("next", CALC, GREEK), ("next", GREEK, READ))),
    ("not_after", "", (3, 3), (2, 2), 2, (("next", GREEK, LATIN),)),
    ("days", "", (1, 1), (2, 1), 1, ()),
)
# Who is Greek, Latin, Calc and Read in SHARED. Calc and Read have the teacher of the group.
OTHERS = {"both of the teacher of the group": (CALC, READ, GREEK, LATIN), "only A": (CALC, LATIN, GREEK, READ),
          "only B": (GREEK, CALC, READ, LATIN)}


class RuleRows(SolveCase):
    """The rules of the sessions, one by one and together."""

    def setUp(self):
        super().setUp()
        self.change("DELETE FROM rules", "UPDATE kinds SET free_day = 'off'", "UPDATE subjects SET max_per_day = 4 WHERE id < 3",
                    "UPDATE blocks SET period = 2 WHERE start IN (610, 910)")

    def school(self, n_a, n_b, n_read=1, who=(GREEK, LATIN, CALC, READ)):
        a, b, calc, read = who
        with self.db:
            self.db.execute("DELETE FROM rules")
            self.db.execute("UPDATE subjects SET max_per_day = ? WHERE id = ?", (max(1, n_a - 4), a))
        for subject, count in ((a, n_a), (b, n_b), (read, n_read), (calc, 11 - n_a - n_b - n_read)):
            self.count(1, subject, count)

    def each_type(self, who):
        """Strict that fits, strict that cannot fit, preferred, off."""
        self.assertEqual({case[0] for case in SHARED}, set(TYPES))
        a, b = who[:2]
        of = dict(zip((GREEK, LATIN, CALC, READ), who))
        for type, choice, fits, too_many, broken, others in SHARED:
            with self.subTest(type=type, choice=choice):
                self.school(*fits, who=who)
                self.add(type, "strict", a, b, choice)
                for seed in (1, 2):
                    self.assertEqual(self.solve(seed=seed), 0)
                    self.assertEqual(self.broken(), {})

                self.school(*too_many, who=who)
                if choice == "either":  # only a period of four has a middle for three sessions
                    self.change("UPDATE blocks SET period = 1")
                for other, first, second in others:
                    self.add(other, "strict", of[first], of[second])
                row = self.add(type, "strict", a, b, choice)
                self.stops("impossible")
                self.change(f"UPDATE rules SET mode = 'preferred' WHERE id = {row}")
                self.assertEqual(self.solve(), 2 * broken)
                self.assertEqual(self.broken(), {(type, "preferred"): 2 * broken})
                self.change(f"UPDATE rules SET mode = 'off' WHERE id = {row}")
                self.assertEqual(self.solve(), 0)
                self.assertEqual(self.broken(), {})
                if choice == "either":
                    self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910)")

    def test_each_type_with_shared_teachers(self):
        self.each_type((GREEK, LATIN, CALC, READ))

    def with_the_teacher_of_the_group(self, name):
        # Blue has too many sessions of Calc and Read for one a day.
        who = OTHERS[name]
        self.change("UPDATE levels SET has_timetable = 0 WHERE id = 2",
                    f"UPDATE subjects SET max_per_day = iif(id = {who[1]}, 1, 4)")
        self.each_type(who)

    def test_each_type_with_both_of_the_teacher_of_the_group(self):
        self.with_the_teacher_of_the_group("both of the teacher of the group")

    def test_each_type_with_only_a_of_the_teacher_of_the_group(self):
        self.with_the_teacher_of_the_group("only A")

    def test_each_type_with_only_b_of_the_teacher_of_the_group(self):
        self.with_the_teacher_of_the_group("only B")

    def test_only_its_levels(self):
        self.school(2, 2)
        self.add("not_same_day", "strict", GREEK, LATIN, level=2)
        self.assertEqual(self.solve(), 0)
        self.add("not_same_day", "strict", GREEK, LATIN, level=1)
        self.stops("impossible")

    def test_the_early_start_keeps_the_rules(self):
        """The first full timetable has all rules of the teacher of the group already."""
        self.school(2, 1)
        self.add("together", "strict", CALC, READ)
        self.add("place", "preferred", READ, choice="last")
        self.add("part", "preferred", CALC, choice="first")
        rules, sessions, _ = solve.Run(solve.read(self.db))._begin()
        solve.save(self.db, solve.read(self.db), sessions)
        self.assertNotIn("strict", {mode for _, mode in self.broken()})
        self.assertEqual(self.broken().total(), rules[0])

    def test_without_the_early_start(self):
        """What it does not find, the search after it does."""
        self.school(2, 2)
        self.add("next", "strict", CALC, GREEK)
        with mock.patch.object(solve.Run, "_begin", return_value=None):
            self.assertEqual(self.solve(), 0)
        self.assertEqual(self.broken(), {})

    def test_conditions_against_the_checker(self):
        """Any week of a group: the model allows it exactly when the checker finds no strict rule broken, at the same cost."""
        self.change("UPDATE blocks SET period = 1 WHERE day_id = 3", "UPDATE subjects SET max_per_day = 4",
                    "INSERT INTO sets VALUES (1, 'One'), (2, 'Two')")
        dice, seen = random.Random(1), Counter()
        for _ in range(120):
            with self.db:
                self.db.execute("DELETE FROM rules")
                self.db.execute("DELETE FROM members")
                for id in (1, 2):
                    for line in dice.sample((11, 12, 13, 14, 15), dice.randint(1, 2)):
                        self.db.execute("INSERT INTO members (set_id, line_id) VALUES (?, ?)", (id, line))
            for subject in (MUSIC, LATIN):  # who can stand beside others at an end
                self.add("place", dice.choice(("off", "off", "strict", "preferred")), subject, choice="either")
            for _ in range(dice.randint(1, 3)):
                type, choice = dice.choice(SHARED)[:2]
                row = self.add(type, dice.choice(("strict", "preferred", "preferred")), *dice.sample(range(1, 6), 2), choice)
                if dice.random() < 0.5:
                    two = type in ("together", "next", "not_same_day", "not_next_day", "not_after")
                    self.change(f"UPDATE rules SET subject_a = NULL, subject_b = NULL, set_a = 1, set_b = {2 if two else 'NULL'} WHERE id = {row}")
            week = [n for n, count in self.db.execute("SELECT id, count FROM lines WHERE level_id = 1") for _ in range(count)]
            dice.shuffle(week)
            places = [(day, start) for day in (1, 2, 3) for start in EARLY]
            with self.db:
                self.db.execute("DELETE FROM sessions")
                self.db.executemany("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (1, ?, ?, ?, 50)",
                                    [(line, *at) for line, at in zip(week, places, strict=True)])
            found = [b.mode for b in check(self.db) if b.group == "Red A" and b.row]

            school, cost = solve.School(solve.read(self.db), early=dice.random() < 0.5), []
            group = school.groups[0]
            m, x = solve.group_model(school, group, cost=cost)
            chosen = {(group.key(line), *at) for line, at in zip(week, places)}
            for at, v in x.items():
                m.add(v == (at in chosen))
            m.minimize(solve.cp_model.LinearExpr.sum(cost))
            solver = solve.cp_model.CpSolver()
            solver.parameters.num_workers = 1
            possible = chosen <= x.keys() and solver.solve(m) == solve.cp_model.OPTIMAL
            self.assertEqual(possible, "strict" not in found)
            if possible:
                self.assertEqual(solver.objective_value, len(found))
            seen[possible, bool(found)] += 1
        self.assertGreater(min(seen[True, True], seen[False, True]), 20, seen)

    def random_school(self, dice):
        """Other hours, periods, shifts and rules, about sets and for some levels."""
        with self.db:
            for table in ("rules", "members", "sets"):
                self.db.execute(f"DELETE FROM {table}")
            for level, subjects in ((1, (MUSIC, GREEK, LATIN)), (2, (MUSIC, LATIN))):
                shared = [dice.randint(1, 3) for _ in subjects]
                calc = dice.randint(2, 12 - sum(shared) - 2) if sum(shared) < 9 else 1
                for subject, count in ((CALC, calc), (READ, 12 - sum(shared) - calc), *zip(subjects, shared)):
                    self.db.execute("UPDATE lines SET count = ? WHERE id = ?", (count, level * 10 + subject))
            for shift, start in ((1, 610), (2, 910)):
                for day in (1, 2, 3):
                    self.db.execute("UPDATE blocks SET period = ? WHERE start = ? AND shift_id = ? AND day_id = ?",
                                    (dice.randint(1, 2), start, shift, day))
            for group in (1, 2, 3):
                self.db.execute("UPDATE groups SET shift_id = ? WHERE id = ?", (dice.randint(1, 2), group))
            self.db.execute("UPDATE groups SET room_id = id")
            for id in (1, 2, 3):
                self.db.execute("INSERT INTO sets VALUES (?, ?)", (id, f"Set {id}"))
                for subject in dice.sample(range(1, 6), 2):
                    # A whole subject, or its line in one level.
                    column, value = dice.choice((("subject_id", subject), ("line_id", 10 + subject)))
                    self.db.execute(f"INSERT INTO members (set_id, {column}) VALUES (?, ?)", (id, value))
        for _ in range(dice.randint(2, 6)):
            type, choice = dice.choice(SHARED)[:2]
            row = self.add(type, dice.choice(("strict", "preferred", "preferred")), *dice.sample(range(1, 6), 2), choice,
                           level=dice.choice((None, None, 1, 2)))
            if dice.random() < 0.4:
                a, b = dice.sample((1, 2, 3), 2)
                self.change(f"""UPDATE rules SET set_a = {a}, set_b = iif(subject_b IS NULL, NULL, {b}),
                                subject_a = NULL, subject_b = NULL WHERE id = {row}""")

    def test_twenty_random_schools(self):
        """Whatever the solver makes, the checker finds no strict rule broken and counts the same preferred ones."""
        self.change("INSERT INTO rooms (id, name) VALUES (3, 'Room 3')", "UPDATE subjects SET max_per_day = 2")
        dice, made, lost = random.Random(2), 0, 0
        while made < 20:
            self.random_school(dice)
            try:
                cost = self.solve(seconds=5)
            except solve.Stopped as stopped:
                self.assertEqual(stopped.reason, "impossible")
                continue
            made += 1
            lost += cost
            self.assertNotIn("strict", {mode for _, mode in self.broken()})
            self.assertEqual(self.broken().total(), cost)
        self.assertGreater(lost, 20)

    def two_lines(self):
        """Greek as two lines that are equal for the solver."""
        self.school(2, 1, n_read=4)
        self.count(1, GREEK, 1)
        self.change("INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES (99, 1, 4, 'Other', 50, 1)")
        self.add("place", "strict", GREEK, choice="first")
        [group] = [g for g in solve.School(solve.read(self.db)).groups if g.id == 1]
        self.assertEqual(group.names[99], group.names[14])

    def test_equal_lines_when_locked_or_old(self):
        self.two_lines()
        self.solve()
        self.assertEqual(self.broken(), {})
        before = sorted(places(self.db))
        for seed in (1, 2):  # each keeps its own line
            self.assertEqual(self.again(seed=seed, threads=2), 0)
            self.assertEqual(sorted(places(self.db)), before)
        self.change("UPDATE sessions SET locked = 1 WHERE line_id = 99")
        locked = [r for r in self.rows() if r[-1]]
        for seed in (1, 2):
            self.solve(seed=seed)
            self.assertEqual([r for r in self.rows() if r[-1]], locked)
            self.assertEqual(self.broken(), {})
        # Both are locked as the same line: one too many, though the two lines together have room for it.
        self.change("UPDATE sessions SET locked = 1, line_id = 99 WHERE line_id = 14")
        self.stops("impossible")

    def test_new_rule_moves_few_sessions(self):
        self.school(2, 1, n_read=4)
        self.solve()
        self.add("not_same_day", "strict", MUSIC, LATIN)
        self.add("part", "preferred", GREEK, choice="first")
        self.assertLess(self.again(threads=2), 18)  # of 36
        self.assertEqual(self.broken(), {})


class Orders(SolveCase):
    """The order in the week. Calc of Red has the lines A to D: 8 sessions, on 3 days of 4."""
    def setUp(self):
        super().setUp()
        self.four_lines()

    def fits(self, mode):
        """One A is free, the other in the last box: nobody says which."""
        return self.order(mode, ["day", "any", "next"], {self.D: 1, self.B: 2}, {self.C: 1}, {self.D: 1}, {self.C: 1, self.A: 1})

    def too_long(self, mode):
        """Four boxes on one day, and only three sessions of Calc fit there: one of each group is out."""
        return self.order(mode, ["day"] * 3, {self.D: 1}, {self.C: 1}, {self.B: 1}, {self.A: 1})

    def test_strict_preferred_off(self):
        for mode in ("strict", "preferred"):
            self.fits(mode)
            for seed in (1, 2):
                self.assertEqual(self.solve(seed=seed, threads=2), 0)
                self.assertEqual(self.broken(), {})
            self.change("DELETE FROM orders")
        order = self.too_long("strict")
        self.stops("impossible")
        self.change(f"UPDATE orders SET mode = 'preferred' WHERE id = {order}")
        self.assertEqual(self.solve(threads=2), 2)  # once for each session, not for all that it stands before
        self.assertEqual(self.broken(), {("order", "preferred"): 2})
        self.change(f"UPDATE orders SET mode = 'off' WHERE id = {order}")
        self.assertEqual(self.solve(threads=2), 0)
        self.assertEqual(self.broken(), {})

    def test_subject_of_a_shared_teacher(self):
        self.change("UPDATE lines SET count = 1 WHERE id = 104", "UPDATE lines SET label = 'First' WHERE id = 14",
                    "INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES (99, 1, 4, 'Second', 50, 1)")
        for mode in ("strict", "preferred"):
            self.order(mode, ["any"], {14: 1}, {99: 1}, subject=GREEK)
            self.assertEqual(self.solve(threads=2), 0)
            self.assertEqual(self.broken(), {})
            self.change("DELETE FROM orders")
        order = self.order("strict", ["day"], {14: 1}, {99: 1}, subject=GREEK)  # Greek is once a day
        self.stops("impossible")
        self.change(f"UPDATE orders SET mode = 'preferred' WHERE id = {order}")
        self.assertEqual(self.solve(threads=2), 2)
        self.assertEqual(self.broken(), {("order", "preferred"): 2})

    def test_with_rules_busy_times_and_another_level(self):
        self.fits("strict")
        self.change("INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES (98, 2, 2, 'Last', 50, 1)",
                    "UPDATE lines SET count = 4 WHERE id = 22")
        self.order("preferred", ["next"], {22: 4}, {98: 1}, level=2, subject=READ)
        self.add("next", "strict", CALC, LATIN)
        self.add("place", "preferred", READ, choice="last")
        self.change("INSERT INTO busy (teacher_id, day_id, start, end, mode) VALUES (1, 1, 500, 550, 'strict'), (2, 2, 800, 850, 'preferred')")
        self.assertEqual(self.solve(threads=2), 0)
        self.assertEqual(self.broken(), {})

    def test_locked_sessions(self):
        for mode in ("strict", "preferred"):
            self.order(mode, ["any", "any"], {self.A: 1}, {self.B: 2}, {self.C: 2})
            with self.db:  # both B on the first day
                self.db.executemany("INSERT INTO sessions (group_id, line_id, day_id, start, minutes, locked) VALUES (1, ?, 1, ?, 50, 1)",
                                    [(self.B, 610), (self.B, 660)])
            self.assertEqual(self.solve(threads=2), 0)
            self.assertEqual(self.broken(), {})
            self.assertEqual(self.one("SELECT count(*) FROM sessions WHERE locked AND line_id = 102 AND day_id = 1"), 2)
            self.assertEqual(self.one("SELECT count(*) FROM sessions WHERE group_id = 1 AND line_id = 101 AND day_id = 1"), 1)
            self.change("DELETE FROM orders", "DELETE FROM sessions")
        # The last one of box 1 at the end of the week.
        self.order("strict", ["any"], {self.A: 2}, {self.B: 2})
        self.change("INSERT INTO sessions (group_id, line_id, day_id, start, minutes, locked) VALUES (1, 101, 3, 660, 50, 1)")
        self.stops("impossible")

    def test_few_sessions_move(self):
        self.solve(threads=2)
        for mode in ("strict", "preferred"):
            order = self.fits(mode)
            self.assertLess(self.again(threads=2), 18)  # of 36
            self.assertEqual(self.broken(), {})
            before = sorted(places(self.db))
            self.assertEqual(self.again(threads=2), 0)
            self.assertEqual(sorted(places(self.db)), before)
            self.change(f"DELETE FROM orders WHERE id = {order}")
            self.solve(threads=2, seed=3)

    def test_without_an_order_the_model_is_the_same(self):
        def model():
            return str(solve.Shared(solve.School(solve.read(self.db))).m.proto)

        before = model()
        order = self.fits("off")
        self.assertEqual(model(), before)
        self.change(f"UPDATE orders SET mode = 'preferred' WHERE id = {order}")
        self.assertEqual(model(), before)
        self.change(f"UPDATE orders SET mode = 'strict' WHERE id = {order}")
        self.assertNotEqual(model(), before)

    def test_conditions_against_the_checker(self):
        """Any week of a group: the model allows it exactly when the checker finds the order kept, at the same cost."""
        self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910) AND day_id < 3", "DELETE FROM rules",
                    "UPDATE subjects SET max_per_day = 4")
        dice, seen = random.Random(1), Counter()
        lines = [n for n, count in self.db.execute("SELECT id, count FROM lines WHERE level_id = 1") for _ in range(count)]
        places = [(day, start) for day in (1, 2, 3) for start in EARLY]
        for _ in range(150):
            dice.shuffle(lines)
            boxes = [Counter()]  # the week cut into boxes, with some free sessions
            for line in lines:
                if line > 100 and dice.random() < 0.8:
                    if boxes[-1] and dice.random() < 0.5:
                        boxes.append(Counter())
                    boxes[-1][line] += 1
            if not boxes[-1]:
                continue
            week, mode = list(lines), dice.choice(("strict", "preferred"))
            if dice.random() < 0.5:
                a, b = dice.sample(range(12), 2)
                week[a], week[b] = week[b], week[a]
            with self.db:
                self.db.execute("DELETE FROM orders")
                self.db.execute("DELETE FROM sessions")
                self.db.executemany("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (1, ?, ?, ?, 50)",
                                    [(line, *at) for line, at in zip(week, places, strict=True)])
            self.order(mode, dice.choices(("any", "any", "any", "day", "next"), k=len(boxes) - 1), *boxes)
            found = [b for b in check(self.db) if b.rule == "order"]
            school, cost = solve.School(solve.read(self.db), early=dice.random() < 0.5, ordered=True), []
            group = school.groups[0]
            m, x = solve.group_model(school, group, cost=cost)
            chosen = {(group.key(line), *at) for line, at in zip(week, places)}
            for at, v in x.items():
                m.add(v == (at in chosen))
            m.minimize(solve.cp_model.LinearExpr.sum(cost))
            solver = solve.cp_model.CpSolver()
            solver.parameters.num_workers = 1
            possible = solver.solve(m) == solve.cp_model.OPTIMAL
            self.assertEqual(possible, mode == "preferred" or not found)
            if possible:
                self.assertEqual(solver.objective_value, len(found))
            seen[mode, bool(found)] += 1
        self.assertGreater(min(seen[mode, some] for mode in ("strict", "preferred") for some in (True, False)), 10, seen)


class RealSchool(Case):
    SEEDS = (1, 2, 3)

    def test_three_seeds(self):
        """The starting values without the orders, two threads, one search after the other. Prints seconds, empty time and memory.
        With the orders 50 s are too short for these numbers: step 510 measured 4 broken and 4 h 45 after 171 s."""
        with self.db:
            self.db.execute("DELETE FROM orders")
        assign.assign(self.db, save=True)
        folder = solve.db.path().parent
        self.db.close()
        code = """if True:
            import sys
            from ecole import solve
            failed = solve.main()
            try:
                import resource
                print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, file=sys.stderr)
            except ImportError:  # Windows
                print(0, file=sys.stderr)
            sys.exit(failed)"""
        for seed in self.SEEDS:
            data = folder / str(seed)
            data.mkdir()
            (data / "ecole.db").write_bytes((folder / "ecole.db").read_bytes())
            env = {**solve.os.environ, "ECOLE_DATA": str(data)}
            run = subprocess.run([sys.executable, "-c", code, "--threads", "2", "--seconds", "50", "--seed", str(seed)],
                                 env=env, capture_output=True, encoding="utf-8")
            out, err = run.stdout, run.stderr
            with self.subTest(seed=seed):
                self.assertEqual(run.returncode, 0, out + err)
                last = json.loads(out.splitlines()[-1])
                self.assertLess(last["seconds"], 60)
                with mock.patch.dict(solve.os.environ, ECOLE_DATA=str(data)):
                    con = self.open()
                # There are too few shared teachers to free an afternoon for every group of the second shift, and to give
                # every exercise of math a place after noon. Which of the two is lost differs.
                broken = check(con)
                self.assertEqual([b for b in broken if b.mode == "strict"], [])
                self.assertLessEqual(len(broken), 3)
                self.assertEqual(con.execute("SELECT count(*) FROM sessions").fetchone()[0], 600)
                full = [e for e in map(json.loads, out.splitlines()) if e["phase"] == "better"]
                empty = sum(minutes for _, minutes in empty_time(con))
                self.assertLess(empty, 14 * 60)  # without the rule: 39 to 47 hours, noon not counted
                school, work = School(con), defaultdict(list)
                for id, group in school.groups.items():
                    for teacher, use in uses_of_teachers(school, group, school.sessions[id]):
                        work[teacher].append(use)
                shared = [work[t["id"]] for t in school.teachers.values() if t["no_holes"] != "off"]
                self.assertLessEqual(max(map(longest_day, shared)), 6 * 60)
                print(f"seed {seed}: first full timetable {full[0]['seconds']} s, best {full[-1]['seconds']} s, "
                      f"empty {empty} minutes, {err.split()[-1]} MB")
