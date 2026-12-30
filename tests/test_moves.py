import random
import subprocess
import sys
import time
from collections import Counter
from unittest import mock

from ecole import api, assign, db, generate, moves, settings
from ecole.check import School, check, empty_time
from tests.test_check import PLACE, Tiny
from tests.test_db import Case
from tests.test_server import Web


class Moves(Tiny, Web):
    """The timetable made by hand: see RED and BLUE in test_check. 50 minutes each, a break after two."""

    def setUp(self):
        super().setUp()
        self.by_hand()

    def id(self, group, day, start):
        return self.one("SELECT id FROM sessions WHERE group_id = ? AND day_id = ? AND start = ?", group, day, start)

    def rows(self):
        return [tuple(r) for r in self.db.execute("SELECT * FROM sessions ORDER BY id")]

    def places(self, session):
        status, found = self.call("GET", f"moves/{session}")
        self.assertEqual(status, 200, found)
        return {(p["day_id"], p["start"]): p for p in found}

    def body(self, session, day, start):
        return {"session": session, "day_id": day, "start": start, "with": self.places(session)[day, start]["with"]}

    def test_places(self):
        found = self.places(self.id(3, 3, 660))  # Latin of Blue A
        self.assertEqual(set(found), {(day, start) for day in (1, 2, 3) for start in (500, 550, 610, 660)} - {(3, 660)})
        good = found[3, 610]
        self.assertEqual((good["grade"], good["force"], good["reasons"], good["with"]),
                         ("good", False, [], [self.id(3, 3, 610)]))
        busy = found[2, 500]  # Red A has Latin
        self.assertEqual((busy["grade"], busy["force"]), ("no", False))
        self.assertEqual(busy["reasons"][0], "Teacher 50 مع Red A في هذا الوقت (يوم Due على 8:20).")

    def test_one_place_has_the_same_session(self):
        same = self.places(self.id(1, 1, 550))[1, 660]  # Calc and Calc
        self.assertEqual((same["grade"], same["force"], same["reasons"]), ("no", False, [moves.SAME]))

    def test_more_empty_time_is_a_warning(self):
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id = 3")
        music = self.id(1, 3, 660)  # Red A until 11:50, Red B from 16:00
        place = self.places(music)[3, 500]
        self.assertEqual((place["grade"], place["force"], place["reasons"]), ("warning", False, [
            moves.MORE_EMPTY.format(teacher="Teacher 30", before="4 سا و10 د", after="6 سا و50 د")]))
        self.assertEqual(self.call("POST", "moves", self.body(music, 3, 500))[0], 200)
        self.assertEqual(self.places(music)[3, 660]["grade"], "good")  # back: less

    def test_hard_session_stays_in_the_first_period(self):
        self.change("UPDATE blocks SET period = 2 WHERE start = 610", "DELETE FROM rules")
        self.hard("strict", 11)
        calc = self.id(1, 1, 550)
        late = self.places(calc)[1, 610]
        self.assertEqual((late["grade"], late["force"]), ("no", True))
        self.assertIn("القاعدة: «الحصص الصعبة»: كل حصة في الفترة الأولى من اليوم.",
                      late["reasons"])

    def test_longer_day_is_a_warning(self):
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id = 3")
        place = self.places(self.id(3, 1, 500))[3, 500]  # a third Music on day 3, 110 minutes before the others
        self.assertEqual((place["grade"], place["force"], place["reasons"]), ("warning", False, [
            generate.MORE_EMPTY.format(teacher="Teacher 30", before="4 سا و10 د", after="6 سا"),
            moves.LONGEST.format(teacher="Teacher 30", before="1 سا و40 د", after="2 سا و30 د")]))

    def test_strict_rule_is_forced_after_a_question(self):
        music = self.id(1, 3, 660)
        place = self.places(music)[3, 610]
        rule = "القاعدة: «Music»: كل حصة في أول الفترة أو آخرها."
        sentence = f"Red A: Music يوم Tre على 10:10. {rule}"
        self.assertEqual((place["grade"], place["force"], place["reasons"]), ("no", True, [rule]))
        self.asks(moves.FORCE.format(reasons=rule), "POST", "moves", self.body(music, 3, 610))
        sheets = self.call("GET", "sheets")[1]
        self.assertEqual((sheets["problem"], sheets["undo"]), (None, True))
        self.assertEqual(sheets["broken"], [{"sentence": sentence, "strict": True, "session": music, "teacher": None}])
        self.assertEqual(self.call("GET", "generate")[1]["old"], api.RULES_BROKEN.format(places="موضع واحد"))
        self.assertEqual([(b.rule, b.mode) for b in check(self.db)], [("place", "strict")])
        self.change(f"UPDATE rules SET mode = 'preferred' WHERE id = {PLACE}")
        self.assertEqual(self.places(music)[3, 660]["grade"], "good")

    def test_a_row_of_the_rules(self):
        self.change("INSERT INTO rules (type, mode, subject_a, subject_b) VALUES ('next', 'strict', 2, 3)")
        music = self.id(1, 3, 660)  # directly after Read
        rule = "القاعدة: «Music»: كل حصة مباشرة بعد حصة من «Read» في نفس الفترة."
        sentence = f"Red A: Music يوم Tre على 8:20. {rule}"
        place = self.places(music)[3, 500]
        self.assertEqual((place["grade"], place["force"], place["reasons"]), ("no", True, [rule]))
        self.asks(moves.FORCE.format(reasons=rule), "POST", "moves", self.body(music, 3, 500))
        sheets = self.call("GET", "sheets")[1]
        self.assertIn({"sentence": sentence, "strict": True, "session": music, "teacher": None}, sheets["broken"])
        self.assertEqual(sheets["problem"], None)
        self.assertEqual(self.call("POST", "moves/undo", {})[0], 200)
        self.change("UPDATE rules SET mode = 'preferred' WHERE type = 'next'")
        place = self.places(music)[3, 500]
        self.assertEqual((place["grade"], place["force"], place["reasons"]), ("warning", False, [rule]))
        self.change("UPDATE rules SET mode = 'off' WHERE type = 'next'")
        self.assertEqual(self.places(music)[3, 500]["grade"], "good")

    def oral_first(self, mode):
        """In Blue, Oral on day 1 at 610 comes before the 4 Read. Returns the id of its session."""
        self.change("INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES (29, 2, 2, 'Oral', 50, 1)",
                    "UPDATE lines SET count = 4 WHERE id = 22", "UPDATE sessions SET line_id = 29 WHERE line_id = 22 AND day_id = 1 AND start = 610")
        self.order(mode, ["any"], {29: 1}, {22: 4}, level=2, subject=2)
        self.assertEqual(check(self.db), [])
        return self.id(3, 1, 610)

    def test_against_the_order_in_the_week(self):
        oral = self.oral_first("strict")
        self.assertEqual(self.places(oral)[1, 550]["grade"], "good")
        place = self.places(oral)[2, 500]
        rule = "القاعدة: حصة «Oral» تأتي قبل حصة «Read» (يوم Uno على 10:10) في ترتيب الأسبوع."
        self.assertEqual((place["grade"], place["force"], place["reasons"]), ("no", True, [rule]))
        before = self.rows()
        self.assertEqual(self.call("POST", "moves", self.body(oral, 2, 500)), (409, {"question": moves.FORCE.format(reasons=rule)}))
        self.assertEqual(self.rows(), before)
        self.change("UPDATE orders SET mode = 'preferred'")
        place = self.places(oral)[2, 500]
        self.assertEqual((place["grade"], place["force"], place["reasons"]), ("warning", False, [rule]))
        self.change("UPDATE orders SET mode = 'off'")
        self.assertEqual(self.places(oral)[2, 500]["grade"], "good")

    def test_an_order_that_is_broken_already(self):
        oral = self.oral_first("strict")
        self.assertEqual(self.call("POST", "moves?sure=1", self.body(oral, 2, 500))[0], 200)
        self.assertEqual([(b.rule, b.detail, b.day, b.start) for b in check(self.db)], [("order", "Oral", "Due", 500)])
        sheets = self.call("GET", "sheets")[1]
        self.assertEqual((sheets["problem"], [b["session"] for b in sheets["broken"]]), (None, [oral]))
        self.assertEqual(self.places(self.id(3, 1, 610))[1, 550]["grade"], "good")  # the Read that the sentence names
        self.assertEqual(self.places(oral)[2, 550]["grade"], "no")  # still at a wrong place
        self.assertEqual(self.places(oral)[1, 610]["grade"], "good")  # back
        self.assertEqual(self.call("POST", "moves/undo", {})[0], 200)
        self.assertEqual(check(self.db), [])

    def test_busy_time_is_forced_after_a_question(self):
        music = self.id(1, 3, 660)
        self.change(f"DELETE FROM rules WHERE id = {PLACE}",
                    "INSERT INTO busy (teacher_id, day_id, start, end) VALUES (30, 3, 610, 660)")
        place = self.places(music)[3, 610]
        sentence = "Teacher 30: له حصة مع Red A يوم Tre على 10:10، وهو وقت لا يعمل فيه."
        self.assertEqual((place["grade"], place["force"], place["reasons"]), ("no", True, [sentence]))
        self.asks(moves.FORCE.format(reasons=sentence), "POST", "moves", self.body(music, 3, 610))
        self.assertEqual([(b.rule, b.mode) for b in check(self.db)], [("busy", "strict")])

    def test_preferred_rule_is_a_warning(self):
        self.change(f"UPDATE rules SET mode = 'preferred' WHERE id = {PLACE}")
        music = self.id(1, 3, 660)
        self.assertEqual(self.places(music)[3, 610]["grade"], "warning")
        self.assertEqual(self.call("POST", "moves", self.body(music, 3, 610)), (200, {}))

    def test_teacher_in_two_places_is_never_possible(self):
        body, before = self.body(self.id(3, 3, 660), 2, 500), self.rows()
        for path in ("moves", "moves?sure=1"):
            status, data = self.call("POST", path, body)
            self.assertEqual((status, *data), (409, "error"))
        self.assertEqual(self.rows(), before)

    def test_place_that_is_not_the_one_on_the_page(self):
        latin = self.id(3, 3, 660)
        body = self.body(latin, 3, 610)
        self.refuses(409, api.STALE, "POST", "moves", body | {"with": [1]})
        self.refuses(409, api.STALE, "POST", "moves", body | {"start": 615})
        self.refuses(404, api.GONE, "POST", "moves", body | {"session": 999})
        self.refuses(400, api.INCOMPLETE, "POST", "moves", {"session": latin})
        self.refuses(404, api.GONE, "GET", "moves/999")
        self.refuses(404, api.UNKNOWN, "GET", "moves/x")

    def test_timetable_that_does_not_fit_the_times(self):
        self.change("UPDATE blocks SET end = 700 WHERE level_id = 2 AND start = 610 AND shift_id = 1")
        self.refuses(409, generate.OLD, "GET", f"moves/{self.id(3, 1, 500)}")

    def test_not_while_a_timetable_is_made(self):
        with mock.patch.object(self.server.generator, "running", return_value=True):
            for path in ("moves", "moves/undo", "moves/lock"):
                self.refuses(409, settings.BUSY, "POST", path, {})
            self.assertEqual(self.call("GET", f"moves/{self.id(3, 1, 500)}")[0], 200)

    def lock(self, locked=True, **what):
        return self.call("POST", "moves/lock", {"locked": locked, **what})

    def test_lock(self):
        def locked():
            return self.one("SELECT count(*) FROM sessions WHERE locked")

        latin, read = self.id(3, 3, 660), self.id(3, 3, 610)
        for what, n in (({"session": latin}, 1), ({"group": 3, "day_id": 3}, 4), ({"group": 3}, 12)):
            self.assertEqual(self.lock(**what), (200, {}))
            self.assertEqual(locked(), n)
            self.assertEqual(self.call("GET", "generate")[1]["locked"], generate.LOCKED.format(n=n))
            self.assertEqual(self.lock(False, **what), (200, {}))
            self.assertEqual(locked(), 0)
        body = self.body(latin, 3, 610)
        for session, reason in ((latin, moves.LOCKED),
                                (read, "حصة «Read» يوم Tre على 10:10 مثبتة في مكانها. الحل: ألغ تثبيتها أولا.")):
            self.lock(session=session)
            self.refuses(409, reason, "POST", "moves?sure=1", body)
            self.lock(False, session=session)
        for what in ({}, {"day_id": 3}, {"session": "1"}, {"session": 1, "group": 1}, {"id": 1}):
            self.assertEqual(self.lock(**what), (400, {"error": api.INCOMPLETE}))
        self.assertEqual(self.lock(session=999), (404, {"error": api.GONE}))

    def test_undo(self):
        self.refuses(409, moves.NOTHING, "POST", "moves/undo", {})
        states, chance = [self.rows()], random.Random(1)
        while len(states) < 26:
            session = chance.choice(states[-1])[0]
            good = [at for at, place in self.places(session).items() if place["grade"] == "good"]
            if good:
                self.assertEqual(self.call("POST", "moves", self.body(session, *chance.choice(good))), (200, {}))
                states.append(self.rows())
                self.assertNotEqual(*states[-2:])
        for _ in range(moves.KEPT):
            states.pop()
            now = self.rows()
            status, answer = self.call("POST", "moves/undo", {})
            self.assertEqual(status, 200)
            self.assertEqual(self.rows(), states[-1])
            self.assertEqual(answer["sessions"], [old[0] for old, new in zip(states[-1], now) if old != new])
        self.assertEqual(len(states), 6)
        self.refuses(409, moves.NOTHING, "POST", "moves/undo", {})

    def test_undo_that_is_not_possible_any_more(self):
        latin = self.id(3, 3, 660)
        self.assertEqual(self.call("POST", "moves", self.body(latin, 3, 610))[0], 200)
        self.lock(session=latin)
        after = self.rows()
        self.assertEqual(self.call("POST", "moves/undo", {})[0], 409)
        self.assertEqual(self.rows(), after)
        self.lock(False, session=latin)
        self.assertEqual(self.call("POST", "moves/undo", {})[0], 200)

    def test_no_undo_into_another_timetable(self):
        self.call("POST", "moves", self.body(self.id(3, 3, 660), 3, 610))
        self.assertEqual(self.one("SELECT count(*) FROM moves"), 1)
        self.change("DELETE FROM sessions WHERE group_id = 3")
        self.assertEqual(self.one("SELECT count(*) FROM moves"), 0)

    def test_neighbours_and_a_new_order(self):
        """One session of 100 minutes takes the place of two, and a block of other lengths is put in another order."""
        self.change("UPDATE lines SET count = 3 WHERE id = 21", "UPDATE lines SET minutes = 100, count = 1 WHERE id = 22",
                    "INSERT INTO lines (id, level_id, subject_id, minutes, count) VALUES (29, 2, 2, 50, 3), (28, 2, 1, 50, 2)",
                    "UPDATE sessions SET line_id = 29 WHERE line_id = 22")
        a, b = self.id(3, 1, 610), self.id(3, 1, 660)  # Read and Read become one long Read
        self.change(f"DELETE FROM sessions WHERE id = {b}", f"UPDATE sessions SET line_id = 22, minutes = 100 WHERE id = {a}")
        found = self.places(a)
        self.assertEqual(found[1, 500]["with"], [self.id(3, 1, 500), self.id(3, 1, 550)])
        self.assertEqual(set(found), {(1, 500), (2, 500), (2, 610), (3, 500), (3, 610)})
        self.assertEqual(self.places(self.id(3, 1, 500))[1, 610]["reasons"],
                         [moves.LENGTH.format(minutes="1 سا و40 د", wanted="50 د")])
        self.call("POST", "moves?sure=1", self.body(a, 2, 500))
        self.assertEqual([tuple(r) for r in self.db.execute(
            "SELECT day_id, start, minutes FROM sessions WHERE group_id = 3 AND (day_id = 2 OR day_id = 1) ORDER BY 1, 2")],
            [(1, 500, 50), (1, 550, 50), (1, 610, 50), (1, 660, 50), (2, 500, 100), (2, 610, 50), (2, 660, 50)])

    def test_new_order_inside_a_block(self):
        long = {"id": 1, "day_id": 1, "start": 500, "minutes": 60}
        short, last = {"id": 2, "day_id": 1, "start": 560, "minutes": 30}, {"id": 3, "day_id": 1, "start": 590, "minutes": 45}
        found = list(moves._options({1: [{"start": 500, "end": 635}]}, [long, short, last], short))
        self.assertEqual(found, [{2: (1, 500), 1: (1, 530)}, {3: (1, 560), 2: (1, 605)}])


class RealSchool(Case):
    def setUp(self):
        super().setUp()
        assign.assign(self.db, save=True)
        self.solve()

    def solve(self):
        done = subprocess.run([sys.executable, "-m", "ecole.solve", "--seconds", "15"], capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertLessEqual({b.rule for b in check(self.db) if b.mode == "strict"}, set())

    def rows(self, where=""):
        return [tuple(r) for r in self.db.execute(f"SELECT * FROM sessions {where} ORDER BY id")]

    def test_every_move_of_three_groups(self):
        with self.db:  # rules that the timetable was not made for: many are broken
            self.db.execute("DELETE FROM orders")  # which session an order names depends on all others: it has its own tests
            self.db.executemany("INSERT INTO rules (type, mode, subject_a, subject_b, choice) VALUES (?, ?, ?, ?, ?)", [
                ("together", "strict", 1, 2, ""), ("next", "preferred", 1, 2, ""), ("not_same_day", "preferred", 2, 3, ""),
                ("not_next_day", "preferred", 3, None, ""), ("part", "strict", 2, None, "first"),
                ("place", "preferred", 3, None, "last"), ("not_after", "preferred", 1, 2, "")])
            self.db.execute("INSERT INTO rules (type, mode, subject_a) VALUES ('days', 'preferred', 2)")
            self.db.execute("INSERT INTO rule_days SELECT max(rules.id), days.id FROM rules, days WHERE days.id = 1")
        groups = [self.one("SELECT min(id) FROM groups WHERE level_id = ? AND shift_id = ?", *key) for key in ((1, 1), (4, 2), (5, 3))]
        tried, slowest, before, was = Counter(), 0, self.rows(), Counter(check(self.db))
        waited = dict(empty_time(self.db))
        for session, in self.db.execute(f"SELECT id FROM sessions WHERE group_id IN ({groups[0]}, {groups[1]}, {groups[2]})").fetchall():
            times = []
            for _ in range(3):  # the best of 3: another program can slow one down
                began = time.perf_counter()
                found = moves.places(School(self.db), session)
                times.append(time.perf_counter() - began)
            slowest = max(slowest, min(times))
            others = [id for id, in self.db.execute("SELECT id FROM sessions WHERE id <> ? AND group_id = "
                                                    "(SELECT group_id FROM sessions WHERE id = ?)", [session, session])]
            self.assertEqual(sorted(id for place in found for id in place["on"]), sorted(others))
            self.assertTrue(all(place["on"] and set(place["on"]) <= set(place["with"]) for place in found))
            for place in found:
                if place["reasons"] == [moves.SAME] or not place["to"]:
                    continue
                self.db.execute("BEGIN")
                moves._put(self.db, [(id, *at) for id, at in place["to"].items()])
                broken = [*(Counter(check(self.db)) - was)]
                longer = sum(minutes > waited[teacher] for teacher, minutes in empty_time(self.db))
                self.db.rollback()
                modes = {b.mode for b in broken}
                with self.subTest(session=session, place=place):
                    self.assertEqual(place["grade"], "no" if "strict" in modes else "warning" if modes or longer or "أطول يوم" in " ".join(place["reasons"]) else "good")
                    self.assertEqual(sum("الوقت الفارغ" in text for text in place["reasons"]), longer)
                    never = {b.rule for b in broken} & moves.NEVER
                    self.assertLessEqual(never, {"teacher_twice"})
                    self.assertEqual(place["force"], "strict" in modes and not never)
                tried[place["grade"]] += 1
        self.assertEqual(self.rows(), before)
        self.assertTrue(min(tried["good"], tried["no"]) > 100, tried)
        self.assertLess(slowest, 0.05)
        print(f"moves: {dict(tried)}, all places of a session in at most {slowest * 1000:.0f} ms")

    def test_thirty_random_locks_are_kept(self):
        chosen = random.Random(2).sample([row[0] for row in self.rows()], 30)
        with self.db:
            self.db.executemany("UPDATE sessions SET locked = 1 WHERE id = ?", [(id,) for id in chosen])
        locked, others = self.rows("WHERE locked"), self.rows("WHERE NOT locked")
        self.assertEqual(len(locked), 30)
        self.solve()
        self.assertEqual(self.rows("WHERE locked"), locked)
        self.assertNotEqual({row[1:] for row in self.rows("WHERE NOT locked")}, {row[1:] for row in others})
