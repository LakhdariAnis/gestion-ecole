import itertools
import random
import time
from collections import Counter
from unittest import mock

from ecole import api, assign, exchange, generate, settings
from ecole.check import SCHOOL_RULES, School, check, empty_time
from tests.test_check import Tiny
from tests.test_db import Case
from tests.test_generate import FAKE
from tests.test_server import Web


class Calls(Web):
    def links(self):
        return sorted(tuple(r) for r in self.db.execute("SELECT * FROM links"))

    def rows(self):
        return [tuple(r) for r in self.db.execute("SELECT * FROM sessions ORDER BY id")]

    def post(self, path, body=None):
        status, data = self.call("POST", "exchange" + path, body or {})
        self.assertEqual(status, 200, data)
        return data

    def ended(self):
        end = time.monotonic() + 120
        while (state := self.call("GET", "exchange")[1])["running"]:
            self.assertLess(time.monotonic(), end, state)
            time.sleep(0.05)
        return state

    def tearDown(self):
        self.server.generator.stop(cancel=True)


class Small(Tiny, Calls):
    """RED and BLUE of test_check, with a second Latin teacher."""

    def setUp(self):
        super().setUp()
        self.by_hand()
        self.kind = self.one("SELECT kind_id FROM teachers WHERE id = 50")
        self.change(f"INSERT INTO teachers (id, name, kind_id) VALUES (51, 'Teacher 51', {self.kind})",
                    "INSERT INTO school VALUES ('search_minutes', '10')")
        self.groups = [g for g, in self.db.execute("SELECT group_id FROM links WHERE teacher_id = 50 ORDER BY 1")]
        self.gives = {"teachers": [50, 51], "groups": [self.groups[:1], []]}

    def clash(self):
        """The second teacher has a session of another group at the time of the first group."""
        self.post("", self.gives)
        a, b = self.groups[:2]
        day, start = self.db.execute("""SELECT day_id, start FROM sessions s JOIN lines n ON n.id = s.line_id
            JOIN subjects j ON j.id = n.subject_id WHERE group_id = ? AND kind_id = ?""", [a, self.kind]).fetchone()
        mine = self.one("""SELECT s.id FROM sessions s JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id
                           WHERE group_id = ? AND kind_id = ?""", b, self.kind)
        self.change(f"UPDATE sessions SET day_id = {day}, start = {start} WHERE id = {mine}")
        return {"teachers": [51, 50], "groups": [[a], []]}

    def fake(self, code):
        patch = mock.patch.object(generate, "COMMAND", ("-c", FAKE + code.replace("\n", "\n    ")))
        patch.start()
        self.addCleanup(patch.stop)

    def test_one_sided_and_back(self):
        links, rows = self.links(), self.rows()
        before = list(self.db.iterdump())
        self.assertEqual(self.post("/look", self.gives)["clashes"], [])
        self.assertEqual(list(self.db.iterdump()), before)
        self.post("", self.gives)
        self.assertIn((self.groups[0], self.kind, 51, 1), self.links())
        self.assertEqual(self.rows(), rows)
        self.assertTrue(self.call("GET", "exchange")[1]["undo"])
        self.assertEqual(self.post("/undo"), {"sessions": [], "exchange": True})
        self.assertEqual((self.links(), self.rows()), (links, rows))
        self.refuses(409, exchange.NOTHING, "POST", "exchange/undo", {})
        # The button تراجع on the sheets takes it back too.
        self.post("", self.gives)
        self.assertEqual(self.call("POST", "moves/undo", {}), (200, {"sessions": [], "exchange": True}))
        self.assertEqual(self.links(), links)

    def test_clash_is_named_and_not_saved(self):
        body = self.clash()
        before = list(self.db.iterdump())
        said = self.post("/look", body)
        self.assertEqual(said["grade"], "clash")
        self.assertEqual({c["teacher"] for c in said["clashes"]}, {"Teacher 50"})
        titles = {id: g["title"] for id, g in School(self.db).groups.items()}
        self.assertEqual(set(said["clashes"][0]["groups"]), {titles[g] for g in self.groups[:2]})
        status, answer = self.call("POST", "exchange", body)
        self.assertEqual((status, answer), (409, {"error": " ".join(said["reasons"])}))
        self.assertEqual(list(self.db.iterdump()), before)

    def test_preferred_rule_is_a_warning(self):
        day = self.one("""SELECT day_id FROM sessions s JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id
                          WHERE group_id = ? AND kind_id = ?""", self.groups[0], self.kind)
        self.change(f"UPDATE teachers SET free_day_id = {day} WHERE id = 51",
                    f"UPDATE kinds SET free_day = 'preferred' WHERE id = {self.kind}")
        said = self.post("/look", self.gives)
        self.assertEqual((said["grade"], len(said["reasons"]), said["clashes"]), ("warning", 1, []))
        self.change(f"UPDATE kinds SET free_day = 'strict' WHERE id = {self.kind}")
        said = self.post("/look", self.gives)
        self.assertEqual((said["grade"], len(said["reasons"]), said["clashes"]), ("clash", 1, []))

    def test_refused(self):
        a = self.groups[0]
        for body in ({}, [], {"teachers": [50, 51]}, {"teachers": [50, 50], "groups": [[a], []]},
                     {"teachers": [50, 51], "groups": [["1"], []]}, {"teachers": [50, 51], "groups": [1, 2]},
                     {"teachers": [50, 2 ** 70], "groups": [[a], []]}):
            self.refuses(400, api.INCOMPLETE, "POST", "exchange/look", body)
        self.refuses(400, exchange.NO_GROUPS, "POST", "exchange", {"teachers": [50, 51], "groups": [[], []]})
        self.refuses(409, api.STALE, "POST", "exchange", {"teachers": [50, 51], "groups": [[], [a]]})
        self.refuses(409, api.STALE, "POST", "exchange", {"teachers": [50, 999], "groups": [[a], []]})
        self.refuses(409, exchange.OTHER_KIND.format(a="Teacher 50", b="Teacher 30"), "POST", "exchange",
                     {"teachers": [50, 30], "groups": [[a], []]})
        self.refuses(409, api.STALE, "POST", "exchange/repair", self.gives)  # no clash
        self.refuses(409, api.STALE, "POST", "exchange/accept", {})
        self.refuses(409, api.STALE, "POST", "exchange/longer", {})
        self.refuses(404, api.UNKNOWN, "POST", "exchange/x", {})
        with mock.patch.object(self.server.generator, "running", return_value=True):
            self.refuses(409, settings.BUSY, "POST", "exchange", self.gives)

    def test_undo_that_is_not_possible_any_more(self):
        self.post("", self.gives)
        a, b = self.groups[:2]
        self.change(f"UPDATE links SET teacher_id = 50 WHERE group_id = {a} AND teacher_id = 51")
        self.refuses(409, exchange.NOT_BACK, "POST", "exchange/undo", {})
        self.change(f"UPDATE links SET teacher_id = 51 WHERE group_id = {a} AND teacher_id = 50",
                    "INSERT INTO moves (before) VALUES ('[]')")
        self.refuses(409, exchange.MOVED_SINCE, "POST", "exchange/undo", {})
        self.change("DELETE FROM sessions WHERE group_id = 3")
        self.refuses(409, exchange.NOTHING, "POST", "exchange/undo", {})

    def test_repair_waits_for_a_yes(self):
        body = self.clash()
        links, rows = self.links(), self.rows()
        self.assertTrue(self.post("/repair", body)["running"])
        state = self.ended()
        self.assertTrue(state["ready"], state)
        self.assertIn(" من 36.", state["moved"])
        self.assertEqual((self.links(), self.rows()), (links, rows))
        self.assertEqual(self.call("GET", "generate")[1]["found"], [])
        # Forgotten, and once more.
        self.assertFalse(self.post("/cancel")["ready"])
        self.refuses(409, api.STALE, "POST", "exchange/accept", {})
        self.post("/repair", body)
        self.ended()
        best = self.server.generator.best
        self.assertFalse(self.post("/accept")["ready"])
        self.assertEqual({b.rule for b in check(self.db) if b.mode == "strict"}, set())
        self.assertEqual(sorted(generate.places(self.db)), sorted(best))
        self.assertIn((self.groups[0], self.kind, 50, 1), self.links())
        self.assertEqual(self.call("GET", "generate")[1]["moved"], state["moved"])
        # A lock since then would be lost.
        old = {row[1:5] for row in rows}
        new = next(row for row in self.rows() if row[1:5] not in old)
        self.change(f"UPDATE sessions SET locked = 1 WHERE id = {new[0]}")
        self.refuses(409, exchange.LOCKED, "POST", "exchange/undo", {})
        self.change("UPDATE sessions SET locked = 0")
        went = self.post("/undo")["sessions"]
        self.assertEqual((self.links(), self.rows()), (links, rows))
        self.assertEqual(len(went), len(generate.moved([r[1:6] for r in rows], best)))
        self.assertFalse(self.call("GET", "exchange")[1]["undo"])

    def test_changed_while_it_waits(self):
        body = self.clash()
        self.post("/repair", body)
        self.assertTrue(self.ended()["ready"])
        id, start = self.rows()[0][0], self.rows()[0][4]
        for change, back in ((f"UPDATE sessions SET start = {start + 1} WHERE id = {id}",
                              f"UPDATE sessions SET start = {start} WHERE id = {id}"),
                             ("UPDATE teachers SET name = 'New' WHERE id = 51",
                              "UPDATE teachers SET name = 'Teacher 51' WHERE id = 51")):
            self.change(change)
            links, rows = self.links(), self.rows()
            self.refuses(409, exchange.CHANGED, "POST", "exchange/accept", {})
            self.assertEqual((self.links(), self.rows()), (links, rows))
            self.change(back)
            self.post("/repair", body)
            self.assertTrue(self.ended()["ready"])

    def test_repair_without_a_solution(self):
        body = self.clash()
        before = list(self.db.iterdump())
        why = "solve.why(solve.Stopped('time', ''), data, 60, 1, 1)"
        self.fake(f"say('stopped', reason='time', reasons=[r._asdict() for r in {why}])")
        self.post("/repair", body)
        state = self.ended()
        self.assertEqual((state["ready"], state["longer"], len(state["found"])), (False, "دقيقتين", 1))
        shown = self.call("GET", "generate")[1]
        self.assertEqual((shown["found"], shown["longer"]), ([], None))
        self.assertTrue(self.post("/longer")["running"])
        self.assertEqual(self.ended()["longer"], "4 دقائق")
        self.assertEqual(self.post("/cancel")["found"], [])
        self.assertEqual(list(self.db.iterdump()), before)

    def test_cancel_and_enough(self):
        body = self.clash()
        before = list(self.db.iterdump())
        self.fake("say('better', sessions=solve.Run(data).timetable()[0])\ntime.sleep(60)")
        for path, ready in (("/cancel", False), ("/enough", True)):
            self.post("/repair", body)
            while not self.server.generator.best:
                time.sleep(0.02)
            state = self.post(path)
            self.assertEqual((state["running"], state["ready"]), (False, ready))
            self.assertEqual(list(self.db.iterdump()), before)


class RealSchool(Calls):
    """The starting school, with a finished timetable."""

    def setUp(self):
        super().setUp()
        assign.assign(self.db, save=True)
        patch = mock.patch.object(generate, "REPAIR_SECONDS", 20)
        patch.start()
        self.addCleanup(patch.stop)
        self.server.generator.start(sure=True)
        self.server.generator.thread.join(20)
        self.server.generator.stop(cancel=False)  # he has enough of it
        self.assertEqual({b.rule for b in check(self.db) if b.mode == "strict"}, set())
        self.groups = {t: [g for g, in self.db.execute("SELECT group_id FROM links WHERE teacher_id = ?", [t])]
                       for t, in self.db.execute("SELECT id FROM teachers")}

    def pairs(self):
        rows = self.db.execute("SELECT t.id, t.kind_id, k.homeroom FROM teachers t JOIN kinds k ON k.id = t.kind_id").fetchall()
        for a, b in itertools.combinations(rows, 2):
            if a["kind_id"] == b["kind_id"] and (self.groups[a["id"]] or self.groups[b["id"]]):
                yield a["homeroom"], {"teachers": [a["id"], b["id"]], "groups": [self.groups[a["id"]], self.groups[b["id"]]]}

    def one_for_one(self, body):
        """Each group of the first teacher for each group of the second."""
        return [body | {"groups": [[a], [b]]} for a, b in itertools.product(*body["groups"])]

    def test_all_pairs(self):
        """The whole checker, after the exchange is really written, says the same as the answer before it."""
        tried, was, waited = Counter(), Counter(check(self.db)), sum(m for _, m in empty_time(self.db))
        chance, times, dump = random.Random(1), [], list(self.db.iterdump())
        for homeroom, whole in self.pairs():
            some = [] if homeroom else self.one_for_one(whole)
            one_sided = whole | {"groups": [whole["groups"][0][:1], []]}
            if whole["groups"][0] and (not homeroom or chance.random() < 0.2):  # many: a part of them is enough
                some.append(one_sided)
            for body in [whole, *some]:
                best = []
                while not best or min(best) > 0.05 and len(best) < 5:  # another program can slow one down
                    began = time.perf_counter()
                    said = exchange.judge(School(self.db), *exchange.read(self.db, body))
                    best.append(time.perf_counter() - began)
                times.append(min(best))
                self.db.execute("BEGIN")
                with mock.patch.object(exchange, "check", return_value=[]):  # only for the undo, and slow
                    exchange.put(self.db, *exchange.read(self.db, body))
                # The rules of a group are the same with another teacher: only the name in them is new.
                def bare(found):
                    return Counter(b._replace(teacher="") if b.group and b.rule != "teacher_twice" else b
                                   for b in found.elements())
                now = Counter(check(self.db))
                new = bare(now) - bare(was)
                longer = sum(m for _, m in empty_time(self.db)) > waited
                real = self.double_bookings()
                self.db.rollback()
                with self.subTest(body=body, said=said):
                    strict = any(b.mode == "strict" for b in new)
                    self.assertEqual(said["grade"], "clash" if strict else "warning" if new or longer else "good")
                    if said["grade"] == "good":
                        self.assertEqual(new, Counter())
                    self.assertEqual({(c["teacher"], frozenset(c["groups"]), c["day"], c["start"]) for c in said["clashes"]}, real)
                    # Without a double booking it is a strict rule of the school, like the free day.
                    self.assertTrue(real or not strict or all(b.rule in SCHOOL_RULES for b in new if b.mode == "strict"))
                    self.assertEqual(bool(said["reasons"]), said["grade"] != "good")
                tried["homeroom" if homeroom else "other", "all" if body is whole else "one-sided" if body is one_sided else "one for one", said["grade"]] += 1
        self.assertEqual(list(self.db.iterdump()), dump)
        self.assertFalse({key for key in tried if key[0] == "homeroom" and key[1:] == ("all", "clash")})
        self.assertTrue(any(grade == "clash" for *_, grade in tried))
        self.assertTrue(any(grade == "good" for *_, grade in tried))
        print(f"exchange: {dict(tried)}, one pair in at most {max(times) * 1000:.0f} ms")
        self.assertLess(max(times), 0.1)

    def double_bookings(self):
        """Found without ecole/check.py."""
        return {(r["name"], frozenset((r["a"], r["b"])), r["day"], r["at"]) for r in self.db.execute("""
            WITH work AS (SELECT s.*, k.teacher_id, l.name || ' ' || g.name AS title FROM sessions s
                JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id
                JOIN links k ON k.group_id = s.group_id AND k.kind_id = j.kind_id
                JOIN groups g ON g.id = s.group_id JOIN levels l ON l.id = g.level_id)
            SELECT t.name, a.title AS a, b.title AS b, d.name AS day, max(a.start, b.start) AS at
            FROM work a JOIN work b ON a.teacher_id = b.teacher_id AND a.day_id = b.day_id AND a.id < b.id
                AND a.start < b.start + b.minutes AND b.start < a.start + a.minutes
            JOIN teachers t ON t.id = a.teacher_id JOIN days d ON d.id = a.day_id""")}

    def test_five_repairs_of_sport_teachers(self):
        sport = self.one("SELECT kind_id FROM subjects WHERE id = 9")
        clashes = [body for homeroom, whole in self.pairs() if not homeroom for body in self.one_for_one(whole)
                   if self.one("SELECT kind_id FROM teachers WHERE id = ?", body["teachers"][0]) == sport
                   and self.post("/look", body)["grade"] == "clash"]
        self.assertGreaterEqual(len(clashes), 5)
        links, rows = self.links(), self.rows()
        for body in random.Random(1).sample(clashes, 5):
            began = time.monotonic()
            self.post("/repair", body)
            state = self.ended()
            self.assertTrue(state["ready"], state)
            self.assertEqual((self.links(), self.rows()), (links, rows))
            self.post("/accept")
            self.assertEqual({b.rule for b in check(self.db) if b.mode == "strict"}, set())
            n = len(generate.moved([r[1:6] for r in rows], generate.places(self.db)))
            print(f"repair: {n} of {len(rows)} sessions moved, {time.monotonic() - began:.0f} s, "
                  f"{len(check(self.db))} preferred rules broken")
            self.post("/undo")
            self.assertEqual((self.links(), self.rows()), (links, rows))
