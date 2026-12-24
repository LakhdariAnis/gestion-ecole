import json
import re
import subprocess
import sys
import time
from collections import Counter
from unittest import mock

from ecole import solve
from ecole.check import check
from tests.test_check import CALC, GREEK, LATIN, MUSIC, READ, Tiny
from tests.test_db import Case


class Solve(Tiny):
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

    def test_edge(self):
        self.change("UPDATE kinds SET free_day = 'off'", "UPDATE subjects SET max_per_day = 3 WHERE id = 3")
        self.count(1, MUSIC, 7)
        self.count(1, CALC, 1)
        self.count(1, READ, 1)
        self.modes("subjects", "edge", f"id = {MUSIC}", "edge")

    def test_edge_of_a_homeroom_subject(self):
        self.change("UPDATE subjects SET max_per_day = 3 WHERE id = 1")
        self.count(2, CALC, 7)
        self.count(2, READ, 3)
        self.modes("subjects", "edge", f"id = {CALC}", "edge")

    def test_same_day(self):
        self.change("UPDATE pairs SET alternate = 'off'")
        self.count(1, LATIN, 2)
        self.count(1, CALC, 3)
        self.modes("pairs", "same_day", "id = 1", "same_day")

    def test_same_day_of_a_homeroom_and_a_shared_subject(self):
        self.change(f"INSERT INTO pairs (subject_a, subject_b) VALUES ({CALC}, {MUSIC})")
        self.modes("pairs", "same_day", f"subject_b = {MUSIC}", "same_day")

    def test_alternate(self):
        self.change("UPDATE pairs SET same_day = 'off'", "UPDATE kinds SET free_day = 'off'")
        self.count(1, GREEK, 3)
        self.count(1, CALC, 3)
        self.modes("pairs", "alternate", "id = 1", "alternate")

    def test_free_day(self):
        self.change("UPDATE pairs SET same_day = 'off', alternate = 'off'")
        self.count(1, GREEK, 3)
        self.count(1, CALC, 3)
        self.modes("kinds", "free_day", "id = 4", "free_day")

    def test_chosen_free_day_is_kept(self):
        for day in (1, 2, 3):
            self.change(f"UPDATE teachers SET free_day_id = {day} WHERE id = 30")
            self.solve()
            self.assertEqual(self.broken(), {})
            self.assertEqual(self.one("""SELECT count(*) FROM sessions JOIN lines n ON n.id = line_id
                                         WHERE subject_id = 3 AND day_id = ?""", day), 0)
        self.change("UPDATE teachers SET free_day_id = 1 WHERE id = 40")  # Greek needs days 1 and 3
        self.stops("impossible")

    def test_hard_sessions_in_the_morning(self):
        self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910)", "UPDATE subjects SET max_per_day = 4",
                    "UPDATE lines SET morning = 1 WHERE id = 22")
        self.solve()
        self.assertEqual(self.one("SELECT count(*) FROM sessions WHERE line_id = 22 AND start >= 610"), 0)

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
        self.change("UPDATE pairs SET alternate = 'preferred', same_day = 'off'", "UPDATE kinds SET free_day = 'off'")
        self.count(1, GREEK, 3)
        self.count(1, CALC, 3)
        real, shared = solve.Run.solver, []

        def cut(run, m, seconds):
            shared.append(m)  # the first model is the one of step 1
            better = m is shared[0] and len([x for x in shared if x is m]) > 1
            return (None, solve.cp_model.UNKNOWN) if better else real(run, m, seconds)

        with mock.patch.object(solve.Run, "solver", cut):
            cost = self.solve()
        self.assertIs(shared[-1], shared[0])
        self.assertEqual(self.broken(), {("alternate", "preferred"): cost})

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


def link(con):
    """Rooms and shared teachers for the starting values, as step 104 will give them."""
    with con:
        load = Counter()
        for group, kind, minutes in con.execute("""
                SELECT g.id, s.kind_id, sum(n.minutes * n.count) FROM groups g JOIN lines n USING (level_id)
                JOIN subjects s ON s.id = n.subject_id JOIN kinds k ON k.id = s.kind_id
                WHERE NOT k.homeroom GROUP BY 1, 2 ORDER BY 3 DESC, 1""").fetchall():
            teacher = min((t["id"] for t in con.execute("SELECT id FROM teachers WHERE kind_id = ?", [kind])),
                          key=lambda t: (load[t], t))
            load[teacher] += minutes
            con.execute("INSERT INTO links (group_id, kind_id, teacher_id) VALUES (?, ?, ?)", (group, kind, teacher))
        for group in con.execute("SELECT id FROM groups ORDER BY id").fetchall():
            con.execute("""
                UPDATE groups SET room_id = (SELECT min(r.id) FROM rooms r WHERE NOT EXISTS (
                    SELECT 1 FROM groups o JOIN blocks a ON a.level_id = o.level_id AND a.shift_id = o.shift_id
                    JOIN blocks b ON b.level_id = groups.level_id AND b.shift_id = groups.shift_id AND b.day_id = a.day_id
                    WHERE o.room_id = r.id AND a.start < b.end AND b.start < a.end)) WHERE id = ?""", [group["id"]])


class RealSchool(Case):
    SEEDS = (1, 2, 3)

    def test_three_seeds_side_by_side(self):
        """The starting values, one thread each. Prints seconds and memory."""
        link(self.db)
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
        runs = []
        for seed in self.SEEDS:
            data = folder / str(seed)
            data.mkdir()
            (data / "ecole.db").write_bytes((folder / "ecole.db").read_bytes())
            env = {**solve.os.environ, "ECOLE_DATA": str(data)}
            runs.append((seed, data, subprocess.Popen(
                [sys.executable, "-c", code, "--threads", "1", "--seed", str(seed)], env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")))
        for seed, data, run in runs:
            out, err = run.communicate()
            with self.subTest(seed=seed):
                self.assertEqual(run.returncode, 0, out + err)
                last = json.loads(out.splitlines()[-1])
                self.assertLess(last["seconds"], 60)
                with mock.patch.dict(solve.os.environ, ECOLE_DATA=str(data)):
                    con = self.open()
                self.assertEqual(check(con), [])
                self.assertEqual(con.execute("SELECT count(*) FROM sessions").fetchone()[0], 600)
                first = next(e["seconds"] for e in map(json.loads, out.splitlines()) if e["best"] is not None)
                print(f"seed {seed}: first full timetable {first} s, best {last['seconds']} s, {err.split()[-1]} MB")
