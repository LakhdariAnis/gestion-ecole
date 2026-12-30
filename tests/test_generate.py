import errno
import os
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

from ecole import assign, db, generate, wording
from ecole.check import check
from ecole.reasons import SENTENCES, Reason, reason
from tests.test_check import CALC, GREEK, Tiny
from tests.test_db import Case
from tests.test_server import Web

# Stands for the solver: says what the test wants, then waits or ends.
FAKE = """if True:
    import json, sys, time
    from contextlib import closing
    from ecole import db, solve
    def say(phase, **more):
        print(json.dumps({"phase": phase, "best": None, **more}), flush=True)
    with closing(db.connect()) as con:
        data = solve.read(con)
    say("shared")
    """


def is_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


class Generate(Tiny, Web):
    def setUp(self):
        super().setUp()
        self.change("INSERT INTO school VALUES ('search_minutes', '10')")

    def tearDown(self):
        generator = self.server.generator
        if generator.running():
            generator.stop(cancel=True)

    def fake(self, code):
        patch = mock.patch.object(generate, "COMMAND", ("-c", FAKE + code.replace("\n", "\n    ")))
        patch.start()
        self.addCleanup(patch.stop)

    def post(self, path="", body=None):
        status, data = self.call("POST", "generate" + path, body or {})
        self.assertEqual(status, 200, data)
        return data

    def until(self, wanted):
        end = time.monotonic() + 30
        while not wanted(state := self.call("GET", "generate")[1]):
            self.assertLess(time.monotonic(), end, state)
            time.sleep(0.02)
        return state

    def ended(self):
        state = self.until(lambda state: not state["running"])
        self.assertIsNotNone(self.server.generator.process.returncode)
        return state

    def rows(self):
        return [tuple(r) for r in self.db.execute("SELECT * FROM sessions ORDER BY id")]

    def test_makes_the_timetable(self):
        before = self.call("GET", "generate")[1]
        self.assertEqual((before["made"], before["old"], before["checks"], before["found"]), (None, None, [], []))
        self.assertTrue(self.post()["running"])
        self.assertEqual(os.getpriority(os.PRIO_PROCESS, self.server.generator.process.pid), max(10, os.getpriority(os.PRIO_PROCESS, 0)))
        state = self.ended()
        self.assertEqual((state["made"], state["wishes"], state["longer"]), ("تم إنشاء توقيت 3 أفواج", [], None))
        self.assertEqual(check(self.db), [])
        self.assertIn("التوقيت جاهز", self.call("GET", "home")[1]["sentence"])
        # Another run asks first.
        before = self.rows()
        self.assertEqual(self.call("POST", "generate", {}), (409, {"question": generate.REPLACE_FEW}))
        self.assertFalse(self.server.generator.running())
        self.assertEqual(self.rows(), before)
        self.assertTrue(self.post("?sure=1")["running"])
        self.assertEqual(self.ended()["made"], "تم إنشاء توقيت 3 أفواج")

    def test_two_ways(self):
        self.assertFalse(self.call("GET", "generate")[1]["exists"])
        self.by_hand()
        before = generate.places(self.db)
        state = self.call("GET", "generate")[1]
        self.assertEqual((state["exists"], state["moved"]), (True, None))
        self.post("?sure=1")
        self.assertEqual(self.ended()["moved"], generate.NONE_MOVED)
        self.assertEqual(sorted(generate.places(self.db)), sorted(before))
        # A teacher cannot come on day 1 any more.
        self.change("UPDATE teachers SET free_day_id = 1 WHERE id = 30")
        self.post("?sure=1")
        said = self.ended()["moved"]
        gone = generate.moved(before, generate.places(self.db))
        self.assertIn(f"{len(gone)} من 36.", said)
        titles = {1: "Red A", 2: "Red B", 3: "Blue A"}
        self.assertEqual({g for g, title in titles.items() if title in said}, {s[0] for s in gone})
        self.change("UPDATE sessions SET locked = 1 WHERE id = (SELECT min(id) FROM sessions)")
        self.assertEqual(self.call("GET", "generate")[1]["moved"], said)
        # Another timetable since then: the line is not true any more.
        self.change("DELETE FROM sessions WHERE group_id = 3")
        self.assertIsNone(self.call("GET", "generate")[1]["moved"])
        self.assertEqual(self.call("POST", "generate", {"new": True}), (409, {"question": generate.REPLACE}))
        self.post("?sure=1", {"new": True})
        self.assertIsNone(self.ended()["moved"])

    def test_longer_compares_with_the_first_timetable(self):
        self.by_hand()
        first = generate.places(self.db)
        generator = self.server.generator
        self.fake("say('better', sessions=solve.Run(data, seed=5).timetable()[0])\nsay('done', proven=False)")
        self.post("?sure=1")
        said = self.ended()["moved"]
        self.assertNotEqual(said, generate.NONE_MOVED)
        self.post("?sure=1", {"longer": True})
        self.assertEqual((self.ended()["moved"], generator.base), (said, first))
        self.change("DELETE FROM sessions WHERE group_id = 3")
        self.post("?sure=1", {"longer": True})
        self.assertEqual(len(generator.base), 24)  # changed by hand: this is the old one now
        self.ended()

    def exchange(self, con):
        con.execute("UPDATE teachers SET free_day_id = 1 WHERE id = 30")

    def test_change_is_saved_with_the_timetable(self):
        self.by_hand()
        day = "SELECT free_day_id FROM teachers WHERE id = 30"
        generator = self.server.generator
        generator.start(sure=True, change=self.exchange)
        self.assertIsNone(self.one(day))  # not before the end
        state = self.ended()
        self.assertTrue(state["made"], state)
        self.assertEqual(self.one(day), 1)
        self.assertEqual(check(self.db), [])

    def test_change_that_fails_saves_nothing(self):
        self.by_hand()
        before = self.rows()
        generator = self.server.generator
        self.fake("say('better', sessions=[(1, 11, 1, 500, 50)])")
        with mock.patch("traceback.print_exc"):
            generator.start(sure=True, change=self.exchange)
            self.assertEqual([r["sentence"] for r in self.ended()["found"]], [reason("wrong").sentence])
        self.assertIsNone(self.one("SELECT free_day_id FROM teachers WHERE id = 30"))
        self.assertEqual(self.rows(), before)

    def test_never_two_at_once(self):
        self.fake("time.sleep(60)")
        self.post()
        process = self.server.generator.process
        self.assertTrue(self.post()["running"])
        self.assertIs(self.server.generator.process, process)

    def test_cancel_keeps_the_old_timetable(self):
        self.by_hand()
        before = self.rows()
        self.fake("say('better', sessions=solve.Run(data).timetable()[0])\ntime.sleep(60)")
        self.post("?sure=1")
        self.assertTrue(self.until(lambda state: state["full"])["running"])
        state = self.post("/cancel")
        self.assertEqual((state["running"], state["cancelled"], state["made"]), (False, True, "تم إنشاء توقيت 3 أفواج"))
        self.assertIsNotNone(self.server.generator.process.returncode)
        self.assertEqual(self.rows(), before)

    def test_enough_keeps_the_best_so_far(self):
        self.fake("time.sleep(0.5)\nsay('better', sessions=solve.Run(data).timetable()[0])\ntime.sleep(60)")
        self.post()
        self.assertTrue(self.post("/enough")["running"])  # nothing to keep yet
        self.until(lambda state: state["full"])
        state = self.post("/enough")
        self.assertEqual((state["running"], state["cancelled"], state["made"]), (False, False, "تم إنشاء توقيت 3 أفواج"))
        self.assertEqual(check(self.db), [])

    def test_look_at_the_best_while_it_searches(self):
        self.by_hand()
        before = self.rows()
        self.assertEqual(self.call("GET", "generate/best")[1], {"over": True})
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id > 1")
        self.fake("""run = solve.Run(data)
say('better', sessions=run.timetable()[0])
while not (db.path().parent / 'go').exists():
    time.sleep(0.02)
say('better', sessions=solve.Run(data, seed=5).timetable()[0])
time.sleep(60)""")
        self.post("?sure=1", {"new": True})
        first = self.until(lambda state: state["full"])
        self.assertIn("الوقت الفارغ", " ".join(first["quality"]))
        shown = self.call("GET", "generate/best")[1]
        self.assertEqual((shown["problem"], shown["since"], shown["undo"], shown["number"]), (None, [], False, first["number"]))
        self.assertNotEqual(shown["lists"]["groups"], self.call("GET", "sheets")[1]["lists"]["groups"])
        self.assertEqual(self.rows(), before)  # looking writes nothing
        (db.path().parent / "go").touch()
        self.until(lambda state: state["number"] > first["number"])
        newest = sorted(self.server.generator.best)
        self.assertFalse(self.post("/enough")["running"])
        self.assertEqual(sorted(generate.places(self.db)), newest)
        self.assertEqual(self.call("GET", "generate/best")[1], {"over": True})

    def test_no_solution_says_why(self):
        self.change("UPDATE subjects SET max_per_day = 1 WHERE id = 1", "UPDATE lines SET count = 3 WHERE id = 11",
                    "UPDATE lines SET count = 5 WHERE id = 12", "UPDATE lines SET count = 4 WHERE id = 21",
                    "UPDATE lines SET count = 6 WHERE id = 22")
        checks = self.call("GET", "generate")[1]["checks"]
        self.assertEqual({(r["level"], r["page"]) for r in checks}, {("stop", "hours.html")})
        self.change("UPDATE lines SET count = 3 WHERE id = 21", "UPDATE lines SET count = 7 WHERE id = 22",
                    "UPDATE subjects SET max_per_day = 3 WHERE id = 2", "UPDATE teachers SET free_day_id = 1 WHERE kind_id > 1")
        self.assertEqual(self.call("GET", "generate")[1]["checks"], [])
        self.post()
        state = self.ended()
        self.assertIsNone(state["made"])
        self.assertTrue(state["found"])
        self.assertEqual({r["level"] for r in state["found"]}, {"stop"})
        self.assertIn("teachers.html", {r["page"] for r in state["found"]})
        # After a change of the school it may not be true any more.
        self.change("UPDATE teachers SET free_day_id = NULL")
        self.assertEqual(self.call("GET", "generate")[1]["found"], [])
        self.assertEqual(self.rows(), [])

    def test_time_is_up(self):
        why = "solve.why(solve.Stopped('time', ''), data, float(sys.argv[3]), 1, 1)"
        self.fake(f"say('stopped', reason='time', reasons=[r._asdict() for r in {why}])")
        self.change("UPDATE school SET value = '4' WHERE key = 'search_minutes'")
        for seconds, longer in (("4 دقائق", "8 دقائق"), ("8 دقائق", "16 دقيقة")):
            self.post("", {"longer": True})  # the first time there is nothing to continue
            state = self.ended()
            self.assertEqual(state["longer"], longer)
            self.assertIn(f"({seconds})", state["found"][0]["sentence"])
        self.post()
        self.assertEqual(self.ended()["longer"], "8 دقائق")

    def minute(self, seconds):
        patch = mock.patch.object(generate, "MINUTE", seconds)
        patch.start()
        self.addCleanup(patch.stop)

    def clashing_wishes(self):
        """The free days and the rules cannot all be kept, but no short search proves it."""
        self.change("UPDATE rules SET mode = 'preferred' WHERE type <> 'place'",
                    "UPDATE kinds SET free_day = 'preferred', no_holes = 'preferred' WHERE id > 1",
                    f"UPDATE lines SET count = 3 WHERE id IN ({10 + GREEK}, {10 + CALC})")

    def test_a_proven_timetable_ends_the_search_at_once(self):
        began = time.monotonic()  # 10 real minutes without a better one would end it
        self.post()
        state = self.ended()
        self.assertEqual((state["longer"], check(self.db)), (None, []))
        self.assertLess(time.monotonic() - began, 30)

    def test_to_go_on_begins_from_the_timetable_that_is_there(self):
        self.clashing_wishes()
        self.fake("""school = json.loads(sys.stdin.readline())
sessions = [tuple(s) for s in school['begin']] or solve.Run(data).timetable()[0]
say('better', sessions=sessions, best=len(school['begin']))
say('done', proven=False)""")
        self.post()
        self.ended()
        first = self.rows()
        self.assertEqual(self.server.generator.event["phase"], "done")
        self.post("?sure=1", {"longer": True})
        self.ended()
        self.assertEqual([r[1:] for r in self.rows()], [r[1:] for r in first])

    def broken_off(self):
        """The program is closed in the middle of a search: a new one has the same folder."""
        self.fake("say('better', sessions=solve.Run(data).timetable()[0])\ntime.sleep(60)")
        self.post("?sure=1", {"new": True})
        self.until(lambda state: state["full"])
        file = generate._unsaved_file()
        while not file.exists():
            time.sleep(0.02)
        generator = self.server.generator
        kept = file.read_bytes()
        generator.stop(cancel=True)
        self.assertFalse(file.exists())  # he did not want it
        file.write_bytes(kept)
        self.server.generator = generate.Generator()
        return generator.best

    def test_what_was_found_is_offered_at_the_next_start(self):
        best = self.broken_off()
        self.assertEqual(self.call("GET", "generate/unsaved")[1], {"found": True, "exists": False})
        self.assertEqual(self.rows(), [])
        state = self.post("/unsaved")
        self.assertEqual((state["made"], state["longer"]), ("تم إنشاء توقيت 3 أفواج", "10 دقائق"))
        self.assertEqual((sorted(generate.places(self.db)), check(self.db)), (sorted(best), []))
        self.assertEqual(self.call("GET", "generate/unsaved")[1]["found"], False)
        self.refuses(409, generate.NO_UNSAVED, "POST", "generate/unsaved", {})

    def test_what_was_found_belongs_to_the_school_as_it_was(self):
        self.by_hand()
        self.broken_off()
        self.assertEqual(self.call("GET", "generate/unsaved")[1], {"found": True, "exists": True})
        before = self.rows()
        for change, back in (("UPDATE teachers SET free_day_id = 1 WHERE id = 30", "UPDATE teachers SET free_day_id = NULL WHERE id = 30"),
                             ("UPDATE sessions SET locked = 1 WHERE id = 1", "UPDATE sessions SET locked = 0"),
                             ("UPDATE sessions SET start = start + 5 WHERE id = 1", "UPDATE sessions SET start = start - 5 WHERE id = 1")):
            with self.subTest(change):
                self.change(change)
                self.assertFalse(self.call("GET", "generate/unsaved")[1]["found"])
                self.refuses(409, generate.NO_UNSAVED, "POST", "generate/unsaved", {})
                self.change(back)
                self.assertTrue(self.call("GET", "generate/unsaved")[1]["found"])
        self.post("/forget")
        self.assertFalse(self.call("GET", "generate/unsaved")[1]["found"])
        self.assertEqual(self.rows(), before)

    def test_a_file_that_is_no_timetable_is_not_offered(self):
        for text in ("", "{", "[]", "{}", '{"school": 1}'):
            generate._unsaved_file().write_text(text, encoding="utf-8")
            self.assertFalse(self.call("GET", "generate/unsaved")[1]["found"])

    def test_wishes_that_are_not_kept(self):
        self.change("UPDATE rules SET mode = 'preferred' WHERE type <> 'place'",
                    "UPDATE kinds SET free_day = 'preferred' WHERE id > 1", f"UPDATE lines SET count = 3 WHERE id = {10 + GREEK}",
                    f"UPDATE lines SET count = 3 WHERE id = {10 + CALC}")
        self.fake("sessions, _ = solve.Run(data).timetable()\nsay('better', sessions=sessions)\nsay('done', proven=False)")
        self.post()
        state = self.ended()
        self.assertEqual(state["made"], "تم إنشاء توقيت 3 أفواج")
        self.assertEqual(state["longer"], "20 دقيقة")
        self.assertEqual(sum(len(wish["places"]) for wish in state["wishes"]), len(check(self.db)))
        wishes = {wish["sentence"]: wish for wish in state["wishes"]}
        self.assertEqual(len(wishes), 5)  # one line for each rule: two rows, and the free day of three types of teachers
        self.assertEqual(wishes["التناوب بين «Greek» و«Latin»: لا تأتي حصص أي منهما في يومين متتاليين"]["places"][:2],
                         ["Red A: «Greek» يوم Due وفي اليوم الذي قبله.", "Red A: «Greek» يوم Tre وفي اليوم الذي قبله."])
        self.assertEqual(wishes["يوم راحة في الأسبوع لKind 4"], {
            "sentence": "يوم راحة في الأسبوع لKind 4", "kept": "محترمة 0 من 1", "places": ["Teacher 40: بدون يوم راحة."]})
        self.assertEqual(wishes["«Greek» و«Latin»: لا تجتمع حصصهما في نفس اليوم"]["kept"], "محترمة 4 من 6")
        some = [bool(wish["places"]) for wish in state["wishes"]]
        self.assertEqual(some, sorted(some, reverse=True))  # those that are always kept come last
        self.assertEqual(wishes["يوم راحة في الأسبوع لKind 3"]["kept"], "محترمة 1 من 1")
        self.change("INSERT INTO busy (teacher_id, day_id, start, end, mode) VALUES (1, 1, 500, 550, 'preferred')")
        busy = next(w for w in self.call("GET", "generate")[1]["wishes"] if w["sentence"] == wording.BUSY)
        self.assertEqual((busy["kept"][:6], len(busy["places"]) < 2), ("محترمة", True))

    def test_the_order_in_the_week_is_a_wish(self):
        self.by_hand()
        self.change("INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES (29, 2, 2, 'Oral', 50, 1)",
                    "UPDATE lines SET count = 4 WHERE id = 22", "UPDATE sessions SET line_id = 29 WHERE line_id = 22 AND day_id = 3")
        self.order("preferred", ["any"], {29: 1}, {22: 4}, level=2, subject=2)
        self.assertEqual(self.call("GET", "generate")[1]["wishes"], [{
            "sentence": "«Read» في Blue: ترتيب الحصص في الأسبوع", "kept": "محترمة 4 من 5", "places": ["Blue A: Oral يوم Tre على 10:10."]}])

    def test_empty_time_in_one_line(self):
        self.by_hand()
        self.assertIsNone(self.call("GET", "generate")[1]["empty"])
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id > 1")
        self.assertEqual(self.call("GET", "generate")[1]["empty"], "الوقت الفارغ بين الحصص في الأسبوع: 16 سا و40 د. "
                         "Teacher 40 (8 سا و20 د)، Teacher 30 (4 سا و10 د)، Teacher 50 (4 سا و10 د).")
        self.change("DELETE FROM groups WHERE id = 2")
        self.assertEqual(self.call("GET", "generate")[1]["empty"], generate.NO_EMPTY)

    def test_broken_down_solver(self):
        self.by_hand()
        before = self.rows()
        for code, key in (("sys.exit(3)", "crashed"), ("print('{\"phase\": \"bet', end='')", "crashed"),
                          ("say('better', sessions=[(1, 11, 1, 500, 50)])", "wrong"),
                          ("say('better', sessions=[(1, 999, 1, 500, 50)])", "crashed")):
            with self.subTest(code=code), mock.patch("traceback.print_exc"):
                self.fake(code)
                self.post("?sure=1")
                self.assertEqual([r["sentence"] for r in self.ended()["found"]], [reason(key).sentence])
                self.assertEqual(self.rows(), before)

    def test_disk_that_takes_nothing(self):
        self.by_hand()
        before = self.rows()
        self.fake("say('better', sessions=solve.Run(data).timetable()[0])")
        for error, key in ((OSError(errno.ENOSPC, ""), "full"), (PermissionError(errno.EACCES, ""), "read_only")):
            with self.subTest(key), mock.patch("traceback.print_exc"), mock.patch.object(db, "copy", side_effect=error):
                self.post("?sure=1")
                self.assertEqual([r["sentence"] for r in self.ended()["found"]], [reason(key).sentence])
                self.assertEqual(self.rows(), before)

    def test_every_reason_leads_to_a_page(self):
        for key, (_, page, _) in SENTENCES.items():
            file = (generate._shown(Reason("stop", "", page))["page"] or "generate.html").split("#")[0]
            self.assertTrue((db.HERE / "web" / file).is_file(), key)

    def test_school_changed_during_the_run(self):
        self.fake("sessions = solve.Run(data).timetable()[0]\nsys.stdout.flush()\ntime.sleep(1)\nsay('better', sessions=sessions)")
        self.post()
        self.change("UPDATE teachers SET free_day_id = 2 WHERE id = 30")
        self.assertEqual([r["sentence"] for r in self.ended()["found"]], [reason("changed").sentence])
        self.assertEqual(self.rows(), [])

    def test_old_timetable_that_does_not_fit_any_more(self):
        self.by_hand()
        self.assertEqual(self.call("GET", "generate")[1]["made"], "تم إنشاء توقيت 3 أفواج")
        self.change("UPDATE groups SET shift_id = 2 WHERE id = 3")
        state = self.call("GET", "generate")[1]
        self.assertEqual((state["made"], state["old"]), (None, generate.OLD))

    def test_unknown_call(self):
        self.refuses(404, generate.api.UNKNOWN, "POST", "generate/x", {})
        self.refuses(404, generate.api.UNKNOWN, "DELETE", "generate")


class Program(Case):
    @unittest.skipIf(os.name == "nt", "looks for the process the Linux way")
    def test_solver_ends_when_the_program_is_killed(self):
        assign.assign(self.db, save=True)
        code = """if True:
            import time
            from ecole.generate import Generator
            generator = Generator()
            generator.start(sure=False)
            while not generator.phase:
                time.sleep(0.02)
            print(generator.process.pid, flush=True)
            time.sleep(60)"""
        with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, encoding="utf-8") as program:
            solver = int(program.stdout.readline())
            self.assertTrue(is_alive(solver))
            program.send_signal(signal.SIGKILL)
        end = time.monotonic() + 5
        while is_alive(solver) and time.monotonic() < end:
            time.sleep(0.02)
        self.assertFalse(is_alive(solver))

    def test_the_server_never_loads_the_solver(self):
        code = "import sys, ecole.server; sys.exit('ortools' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 0)
