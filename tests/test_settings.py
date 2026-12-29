import sqlite3
import subprocess
import sys
from contextlib import closing
from unittest import mock

from ecole import api, assign, db, reasons, settings, solve, wording
from ecole.check import check, kept
from tests.test_db import Case
from tests.test_server import Web

SCIENCE, SPORT, FRENCH, ENGLISH = 4, 9, 10, 11
LEVELS = [1, 2, 3, 4, 5]
HARD = wording.sentence("part", "first", db.HARD)


INSPECTOR = {  # without the one about sport, which was always there
    "«درس الرياضيات»: كل حصة في الفترة الأولى من اليوم": "preferred",
    "«تطبيقات الرياضيات»: كل حصة بعد الفترة الأولى من اليوم": "preferred",
    "«تطبيقات الرياضيات»: قبل كل حصة حصة خاصة بها من «درس الرياضيات» في نفس اليوم": "strict",
    "«مواد الإيقاظ»: كل حصة في آخر الفترة": "preferred",
    "«الرياضيات والتراكيب اللغوية»: لا تأتي أي حصة بعد «التربية الفنية» في نفس الفترة": "preferred",
    "«التربية الإسلامية»: كل حصة في أول الفترة": "preferred",
    "«التربية الإسلامية»: كل حصة في الفترة الأولى من اليوم": "preferred",
    "«ألعاب رياضياتية»: كل حصة يوم الخميس": "preferred"}


class Settings(Web):
    def ok(self, method, path, body=None):
        status, data = self.call(method, path, body)
        self.assertEqual(status, 200, data)
        return data

    def rules(self):
        return {rule["sentence"]: rule["mode"] for rule in self.ok("GET", "settings/rules")["rules"]}

    def school(self):
        """All that is in the database, without the numbers of the rows that are written again."""
        tables = {t: [dict(r) for r in self.db.execute(f"SELECT * FROM {t}")] for t in (*api.TABLES, "sessions")}
        for table in ("lines", "blocks", "rules"):
            for row in tables[table]:
                del row["id"]
        tables["hard"] = [tuple(r) for r in self.db.execute(
            f"SELECT level_id, subject_id, label, minutes, count FROM lines n WHERE {api.IS_HARD}")]
        tables["members"] = [tuple(r) for r in self.db.execute("""
            SELECT s.name, m.subject_id, n.level_id, n.subject_id, n.label, n.minutes
            FROM members m JOIN sets s ON s.id = m.set_id LEFT JOIN lines n ON n.id = m.line_id""")]
        tables["sentences"] = [r["sentence"] for r in api.rules(self.db)]
        return {t: sorted(map(repr, rows)) for t, rows in tables.items()}

    def session(self):
        """One session in the timetable of group 5, of the first line of its level. Returns the line."""
        line = self.one("SELECT min(id) FROM lines WHERE level_id = 1")
        with self.db:
            self.db.execute("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (5, ?, 1, 480, 60)", [line])
        return line

    def reset(self, page):
        self.assertEqual(self.call("POST", "settings/reset?sure=1", {"page": page}), (200, {}))


class Rules(Settings):
    def test_sentences(self):
        self.assertEqual(self.rules(), {
            HARD: "preferred",
            "«التربية البدنية»: كل حصة في أول الفترة أو آخرها": "strict",
            "«اللغة الفرنسية»: كل حصة في أول الفترة أو آخرها": "strict",
            "«اللغة الإنجليزية»: كل حصة في أول الفترة أو آخرها": "strict",
            "«اللغة الفرنسية» و«اللغة الإنجليزية»: لا تجتمع حصصهما في نفس اليوم": "strict",
            "التناوب بين «اللغة الفرنسية» و«اللغة الإنجليزية»: لا تأتي حصص أي منهما في يومين متتاليين": "preferred",
            **INSPECTOR,
            "يوم راحة في الأسبوع لأستاذ التربية البدنية": "strict",
            "يوم راحة في الأسبوع لأستاذ اللغة الفرنسية": "strict",
            "يوم راحة في الأسبوع لأستاذ اللغة الإنجليزية": "strict",
            "ساعات موزعة على الأيام وبلا وقت فارغ لأستاذ التربية البدنية": "preferred",
            "ساعات موزعة على الأيام وبلا وقت فارغ لأستاذ اللغة الفرنسية": "preferred",
            "ساعات موزعة على الأيام وبلا وقت فارغ لأستاذ اللغة الإنجليزية": "preferred",
            "مساء فارغ في الأسبوع لأستاذ اللغة العربية": "preferred"})

    def test_change_where_it_says(self):
        for rule in self.ok("GET", "settings/rules")["rules"]:
            self.ok("PUT", f"{rule['table']}/{rule['id']}", {rule["field"]: "off"})
        after = self.rules()
        self.assertEqual((len(after), set(after.values())), (21, {"off"}))  # a rule that is off can come back

    def test_hard_sessions_go_back_with_the_rules_only(self):
        rule = next(r for r in self.ok("GET", "settings/rules")["rules"] if r["sentence"] == HARD)
        self.ok("PUT", f"rules/{rule['id']}", {"mode": "strict"})
        self.assertNotEqual(self.call("PUT", f"rules/{rule['id']}", {"mode": "often"})[0], 200)
        self.reset("school")
        self.assertEqual(self.rules()[HARD], "strict")
        self.reset("rules")
        self.assertEqual(self.rules()[HARD], "preferred")

    def test_no_holes_is_never_strict(self):
        for rule in self.ok("GET", "settings/rules")["rules"]:
            self.assertEqual("strict" in rule["modes"], rule["field"] != "no_holes")
        self.assertEqual(self.call("PUT", "kinds/2", {"no_holes": "strict"})[0], 409)

    def save(self, type, **values):
        return self.ok("POST", "settings/rule", {"type": type, "levels": LEVELS, **values})["id"]

    def test_add_change_and_remove(self):
        """One rule of each type: added, read back, changed, each mode, removed."""
        for type, values, sentence, change, after in (
                ("together", {"subject_a": 2, "subject_b": SCIENCE}, "«التربية العلمية والتكنولوجية»: قبل كل حصة حصة خاصة بها من «الرياضيات» في نفس اليوم",
                 {"subject_b": 6}, "«التاريخ»: قبل كل حصة حصة خاصة بها من «الرياضيات» في نفس اليوم"),
                ("next", {"subject_a": 1, "subject_b": 6}, "«التاريخ»: كل حصة مباشرة بعد حصة من «اللغة العربية» في نفس الفترة",
                 {"subject_a": 2}, "«التاريخ»: كل حصة مباشرة بعد حصة من «الرياضيات» في نفس الفترة"),
                ("not_same_day", {"subject_a": 6, "subject_b": 7}, "«التاريخ» و«الجغرافيا»: لا تجتمع حصصهما في نفس اليوم",
                 {"levels": [4]}, "«التاريخ» و«الجغرافيا»: لا تجتمع حصصهما في نفس اليوم (السنة الرابعة)"),
                ("not_next_day", {"subject_a": 6}, "«التاريخ»: لا تأتي الحصص في يومين متتاليين",
                 {"subject_b": 7}, "التناوب بين «التاريخ» و«الجغرافيا»: لا تأتي حصص أي منهما في يومين متتاليين"),
                ("part", {"subject_a": 6, "choice": "second"}, "«التاريخ»: كل حصة بعد الفترة الأولى من اليوم",
                 {"choice": "first"}, "«التاريخ»: كل حصة في الفترة الأولى من اليوم"),
                ("place", {"set_a": 1, "choice": "first"}, f"«{db.HARD}»: كل حصة في أول الفترة",
                 {"choice": "last"}, f"«{db.HARD}»: كل حصة في آخر الفترة"),
                ("not_after", {"subject_a": 7, "set_b": 1}, f"«{db.HARD}»: لا تأتي أي حصة بعد «الجغرافيا» في نفس الفترة",
                 {"subject_a": 6}, f"«{db.HARD}»: لا تأتي أي حصة بعد «التاريخ» في نفس الفترة"),
                ("days", {"subject_a": 6, "days": [5]}, "«التاريخ»: كل حصة يوم الخميس",
                 {"days": [4, 5]}, "«التاريخ»: كل حصة في أحد هذه الأيام: الأربعاء، الخميس")):
            with self.subTest(type):
                tried = self.ok("POST", "settings/try-rule", {"type": type, "levels": LEVELS, **values})
                self.assertEqual(tried, {"sentence": sentence, "now": settings.NO_TIMETABLE, "isKept": True})
                self.assertNotIn(sentence, self.rules())
                id = self.save(type, **values)
                self.assertEqual(self.rules()[sentence], "strict")
                about = next(r["about"] for r in self.ok("GET", "settings/rules")["rules"] if (r["table"], r["id"]) == ("rules", id))
                self.assertEqual(about["levels"], LEVELS)
                self.ok("PUT", f"rules/{id}", {"mode": "off"})
                self.assertEqual(self.ok("POST", "settings/try-rule", about | change)["now"], settings.NO_TIMETABLE)
                self.assertEqual(self.ok("POST", "settings/rule", about | change)["id"], id)
                self.assertNotIn(sentence, self.rules())
                self.assertEqual(self.rules()[after], "off")  # the mode stays
                self.ok("POST", "settings/rule", about)
                self.assertEqual(self.rules()[sentence], "off")
                self.asks(f"حذف القاعدة: {sentence}؟", "DELETE", f"rules/{id}")
                self.assertEqual(len(self.rules()), 21)

    def test_refused_rules(self):
        same = self.ok("POST", "settings/set", {"name": "x", "subjects": [6], "lines": []})["id"]
        before = list(self.db.iterdump())
        good = {"type": "not_same_day", "subject_a": 6, "subject_b": 7, "levels": LEVELS}
        for change, status, sentence in (
                ({"subject_a": FRENCH, "subject_b": ENGLISH}, 409, settings.SAME_RULE),
                ({"subject_a": ENGLISH, "subject_b": FRENCH}, 409, settings.SAME_RULE),
                ({"type": "place", "subject_a": SPORT, "subject_b": None, "choice": "either"}, 409, settings.SAME_RULE),
                ({"subject_b": 6}, 409, settings.SAME_SESSIONS), ({"subject_b": None, "set_b": same}, 409, settings.SAME_SESSIONS),
                ({"subject_a": None}, 409, settings.NOT_CHOSEN), ({"subject_b": None}, 409, settings.NOT_CHOSEN),
                ({"levels": []}, 409, settings.NO_LEVELS), ({"type": "days", "subject_b": None}, 409, settings.NO_DAYS),
                ({"levels": [99]}, 409, api.STALE), ({"subject_b": 99}, 409, api.STALE), ({"id": 99}, 404, api.GONE),
                ({"days": [1]}, 409, api.INCOMPLETE), ({"choice": "first"}, 409, api.INCOMPLETE), ({"set_a": 1}, 409, api.INCOMPLETE),
                ({"type": "often"}, 409, api.INCOMPLETE), ({"type": None}, 409, api.INCOMPLETE), ({"levels": 1}, 400, api.INCOMPLETE),
                ({"levels": ["1"]}, 400, api.INCOMPLETE), ({"subject_a": [6]}, 400, api.INCOMPLETE), ({"mode": "off"}, 400, api.INCOMPLETE)):
            with self.subTest(change):
                self.refuses(status, sentence, "POST", "settings/rule", good | change)
                status, data = self.call("POST", "settings/try-rule", good | change)
                self.assertIn(sentence, (data.get("problem"), data.get("error")))
        for body in (None, [], {}, "x"):
            self.assertEqual(self.call("POST", "settings/rule", body)[0], 400)
        self.assertEqual(list(self.db.iterdump()), before)
        self.save("not_same_day", subject_a=FRENCH, subject_b=ENGLISH, levels=[4])  # for other levels it is another rule

    def test_the_opposite_of_a_strict_rule(self):
        self.save("days", subject_a=6, days=[1])
        body = {"type": "days", "subject_a": 6, "days": [5], "levels": LEVELS}
        problem = self.ok("POST", "settings/try-rule", body)["problem"]
        self.assertIn("(1) «التاريخ»: كل حصة يوم الأحد\n(2) «التاريخ»: كل حصة يوم الخميس", problem)
        self.asks(settings.AS_PREFERRED.format(reason=problem), "POST", "settings/rule", body)
        self.assertEqual(self.rules()["«التاريخ»: كل حصة يوم الخميس"], "preferred")

    def test_a_rule_without_sessions(self):
        self.ok("POST", "settings/set", {"name": "x", "subjects": [], "lines": []})
        body = {"type": "place", "set_a": self.one("SELECT max(id) FROM sets"), "choice": "last", "levels": LEVELS}
        self.assertEqual(self.ok("POST", "settings/try-rule", body)["now"], settings.NO_SESSIONS)

    def test_closed_while_a_rule_is_saved(self):
        """The program ends when all is written but not saved: the rule stays as it was, with its days."""
        id = self.save("days", subject_a=6, days=[1, 2])
        before = list(self.db.iterdump())
        code = f"""if True:
            import os
            from ecole import settings
            settings._what_rules_say = lambda con: os._exit(7)
            settings.answer("POST", ["rule"], {{"id": {id}, "type": "days", "subject_a": 7, "days": [5], "levels": [1]}})"""
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 7)
        self.assertEqual(list(self.open().iterdump()), before)
        self.save("days", subject_a=7, days=[5])

    def test_full_disk(self):
        connect = db.connect

        def small():
            con = connect()
            con.execute(f"PRAGMA max_page_count = {pages}")
            return con

        pages = self.one("PRAGMA page_count")
        junk = "INSERT INTO rules (type, mode, subject_a, choice) VALUES ('place', 'off', 6, 'last')"
        with closing(small()) as con, self.assertRaises(sqlite3.OperationalError):
            while True:
                con.execute(junk)
                con.commit()
        before = list(self.db.iterdump())
        body = {"type": "days", "subject_a": 6, "days": [5], "levels": LEVELS}
        with mock.patch.object(db, "connect", small), mock.patch("traceback.print_exc"):
            self.refuses(507, api.DISK_FULL, "POST", "settings/rule", body)
        self.assertEqual(list(self.db.iterdump()), before)
        self.ok("POST", "settings/rule", body)

    def test_a_set_whose_only_subject_is_removed(self):
        """The set and its strict rule stay, and do nothing."""
        with self.db:
            self.db.execute("INSERT INTO subjects (id, name, short, color, kind_id) SELECT 99, 'x', 'x', color, kind_id FROM subjects WHERE id = 6")
        set = self.ok("POST", "settings/set", {"name": "y", "subjects": [99], "lines": []})["id"]
        id = self.save("place", set_a=set, choice="last")
        before = [r.sentence for r in reasons.find(self.db)]
        self.assertEqual(self.call("DELETE", "subjects/99?sure=1")[0], 200)
        row = next(row for row in self.ok("GET", "settings/sets")["rows"] if row["id"] == set)
        self.assertEqual((row["contents"], row["rules"]), ("", "«y»: كل حصة في آخر الفترة"))
        self.assertEqual([r.sentence for r in reasons.find(self.db)], before)
        self.assertNotIn(id, kept(self.db, check(self.db)))
        assign.assign(self.db, save=True)
        self.assertNotIn(id, {r.row for g in solve.School(solve.read(self.db)).groups for r in g.rules})

    def test_the_sets_of_the_beginning_come_back(self):
        """Also when he changed them, but not a session that the beginning does not know."""
        before = self.school()
        id = self.one("SELECT id FROM sets WHERE name = ?", db.HARD)
        self.ok("POST", "settings/set", {"id": id, "name": db.HARD, "subjects": [SPORT], "lines": []})
        self.save("place", set_a=id, choice="last", levels=[1])
        self.reset("rules")
        self.assertEqual(self.school(), before)
        with self.db:
            self.db.execute("UPDATE lines SET minutes = 50 WHERE id = (SELECT min(line_id) FROM members)")
        before = self.school()
        self.reset("rules")
        self.assertEqual(self.school(), before)


class Inspector(Settings):
    """The button «إضافة قواعد السيد المفتش»."""

    def setUp(self):
        super().setUp()
        self.new = self.school()
        with self.db:
            self.before_inspector()

    def press(self):
        return self.ok("POST", "settings/inspector?sure=1", {})["added"]

    def test_a_file_from_before_has_them_once(self):
        before = self.rules()
        status, data = self.call("POST", "settings/inspector", {})
        self.assertEqual(status, 409)
        for sentence, mode in INSPECTOR.items():
            self.assertIn(f"• {sentence} ({settings.MODES[mode]})", data["question"])
        self.assertIn("وتخرج حصص «تطبيقات الرياضيات» من", data["question"])
        self.assertEqual(self.rules(), before)
        self.assertEqual(self.press(), 8)
        after = self.school()
        for table in ("members", "sentences", "hard", "rule_days"):
            if table in after:
                self.assertEqual(after[table], self.new[table], table)
        dump = list(self.db.iterdump())
        self.assertEqual(self.ok("POST", "settings/inspector", {}), {"added": 0})  # and asks nothing
        self.assertEqual(list(self.db.iterdump()), dump)

    def test_what_he_chose_stays(self):
        """His own rules, rules of the inspector that he changed, a set with another name. Only the removed one comes back."""
        self.press()
        with self.db:
            for sql in ("UPDATE rules SET mode = 'off' WHERE type = 'together'",
                        "UPDATE rules SET choice = 'last' WHERE subject_a = 3 AND type = 'place'",
                        "UPDATE sets SET name = 'mine' WHERE name = 'درس الرياضيات'",
                        "DELETE FROM rules WHERE type IN ('not_after', 'not_next_day')", "UPDATE rule_days SET day_id = 4"):
                self.db.execute(sql)
        before = self.rules()
        self.assertEqual(self.press(), 1)
        added = "«الرياضيات والتراكيب اللغوية»: لا تأتي أي حصة بعد «التربية الفنية» في نفس الفترة"
        self.assertEqual(self.rules(), before | {added: "preferred"})
        self.assertEqual(self.one("SELECT count(*) FROM sets"), 6)

    def test_another_school(self):
        """Another last day, a subject less, a level more, and too few lessons for the strict rule."""
        with self.db:
            for sql in ("UPDATE days SET active = 0 WHERE id = 5", "DELETE FROM lines WHERE subject_id = 8",
                        "DELETE FROM subjects WHERE id = 8", "INSERT INTO levels (id, name, pos) VALUES (20, 'new', 9)",
                        "UPDATE lines SET count = 2 WHERE subject_id = 2 AND minutes = 60",
                        "INSERT INTO lines (level_id, subject_id, minutes, count) VALUES (20, 2, 60, 5)"):
                self.db.execute(sql)
        self.assertEqual(self.press(), 7)  # no art, so no rule about it
        rules = self.rules()
        self.assertIn("«ألعاب رياضياتية»: كل حصة يوم الأربعاء", rules)
        self.assertEqual(rules["«تطبيقات الرياضيات»: قبل كل حصة حصة خاصة بها من «درس الرياضيات» في نفس اليوم"], "preferred")
        self.assertEqual(self.one("""SELECT count(*) FROM members JOIN sets s ON s.id = set_id JOIN lines n ON n.id = line_id
                                     WHERE s.name = 'درس الرياضيات' AND level_id = 20"""), 1)


class Sets(Settings):
    def setUp(self):
        super().setUp()
        with self.db:
            self.before_inspector()  # one set to begin with

    def sets(self):
        return {row["name"]: row for row in self.ok("GET", "settings/sets")["rows"]}

    def lines(self, subject, minutes, label=""):
        return [row["id"] for row in self.db.execute(
            "SELECT id FROM lines WHERE subject_id = ? AND minutes = ? AND label = ? ORDER BY id", [subject, minutes, label])]

    def save(self, name, subjects=(), lines=(), **more):
        return self.ok("POST", "settings/set", {"name": name, "subjects": [*subjects], "lines": [*lines], **more})["id"]

    def rule(self, **values):
        with self.db:
            self.db.execute(f"INSERT INTO rules ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", [*values.values()])

    def test_a_session_is_chosen_once_for_all_levels(self):
        maths = next(s for s in self.ok("GET", "settings/sets")["subjects"] if s["id"] == 2)
        self.assertEqual([s["name"] for s in maths["sessions"]], ["60 دقيقة", "30 دقيقة", "ألعاب رياضياتية 30 دقيقة"])
        self.assertEqual(sorted(maths["sessions"][0]["lines"]), self.lines(2, 60))
        self.assertEqual(len(self.lines(2, 60)), 5)

    def test_make_and_change(self):
        lesson = self.save(" درس  الرياضيات ", lines=self.lines(2, 60))
        waking = self.save("مواد الإيقاظ", [SCIENCE, 6, 7])
        found = self.sets()
        self.assertEqual((found["درس الرياضيات"]["id"], found["درس الرياضيات"]["contents"]), (lesson, "الرياضيات: 60 دقيقة"))
        self.assertEqual(found["مواد الإيقاظ"]["contents"], "التربية العلمية والتكنولوجية، التاريخ، الجغرافيا")
        self.assertEqual((found["مواد الإيقاظ"]["rules"], found["مواد الإيقاظ"]["fixed"]), ("", False))
        self.rule(type="together", mode="strict", set_a=lesson, set_b=waking)
        self.assertEqual(self.save("الإيقاظ", [6], self.lines(2, 60) + self.lines(6, 30), id=waking), waking)
        row = self.sets()["الإيقاظ"]
        self.assertEqual(row["contents"], "التاريخ\nالرياضيات: 60 دقيقة")
        self.assertEqual((row["subjects"], sorted(row["lines"])), ([6], self.lines(2, 60)))  # history is there once
        self.assertEqual(row["rules"], "«الإيقاظ»: قبل كل حصة حصة خاصة بها من «درس الرياضيات» في نفس اليوم")
        self.assertEqual(self.sets()["درس الرياضيات"]["rules"], row["rules"])

    def test_all_sessions_are_the_subject(self):
        self.save("x", lines=self.lines(6, 30) + self.lines(6, 45))
        self.assertEqual((self.sets()["x"]["subjects"], self.sets()["x"]["lines"]), ([6], []))

    def test_some_levels_only(self):
        """The box of the page hours can choose a session in one level."""
        first, *_ = lines = self.lines(3, 30)
        self.save("x", lines=[first])
        self.assertEqual(self.sets()["x"]["contents"], "التربية الإسلامية: 30 دقيقة (السنة الأولى)")
        self.assertEqual(self.sets()["x"]["lines"], [first])
        self.assertGreater(len(lines), 1)

    def test_an_empty_set(self):
        self.save("x")
        self.assertEqual((self.sets()["x"]["contents"], self.sets()["x"]["subjects"]), ("", []))

    def test_wrong_values(self):
        id = self.save("x", [1])
        removed = self.session()
        with self.db:
            self.db.execute("UPDATE lines SET level_id = NULL WHERE id = ?", [removed])
        before = list(self.db.iterdump())
        good = {"name": "y", "subjects": [1], "lines": []}
        empty, taken = "الاسم فارغ. اكتب الاسم ثم احفظ من جديد.", "هذا الاسم موجود من قبل. اكتب اسما آخر."
        for change, status, sentence in (
                ({"name": "  "}, 409, empty), ({"name": None}, 409, empty), ({"name": "x"}, 409, taken), ({"name": ["y"]}, 400, api.INCOMPLETE),
                ({"id": id, "name": db.HARD}, 409, taken), ({"id": 99}, 404, api.GONE), ({"id": [id]}, 400, api.INCOMPLETE),
                ({"subjects": [99]}, 409, api.STALE), ({"lines": [9999]}, 409, api.STALE), ({"lines": [removed]}, 409, api.STALE),
                ({"subjects": None}, 400, api.INCOMPLETE), ({"subjects": 1}, 400, api.INCOMPLETE), ({"lines": ["1"]}, 400, api.INCOMPLETE),
                ({"lines": [True]}, 400, api.INCOMPLETE), ({"lines": [[1]]}, 400, api.INCOMPLETE), ({"other": 1}, 400, api.INCOMPLETE)):
            with self.subTest(change):
                self.refuses(status, sentence, "POST", "settings/set", good | change)
        for body in (None, [], {}, "x", {"name": "y"}):
            self.assertEqual(self.call("POST", "settings/set", body)[0], 400)
        self.assertEqual(self.call("DELETE", "sets/99")[0], 404)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_delete_names_the_rules(self):
        free, used, both = self.save("a", [1]), self.save("b", [2]), self.save("c", [3])
        self.asks("حذف مجموعة الحصص «a»؟ الحصص نفسها تبقى في المستويات.", "DELETE", f"sets/{free}")
        self.rule(type="place", mode="strict", set_a=used, choice="last")
        self.asks("حذف مجموعة الحصص «b»؟ الحصص نفسها تبقى في المستويات. تحذف معها القاعدة التي تستعملها:\n"
                  "«b»: كل حصة في آخر الفترة", "DELETE", f"sets/{used}")
        self.rule(type="place", mode="off", set_a=both, choice="first")
        self.rule(type="not_after", mode="strict", subject_a=1, set_b=both)
        self.asks("حذف مجموعة الحصص «c»؟ الحصص نفسها تبقى في المستويات. تحذف معها القواعد التي تستعملها:\n"
                  "«c»: كل حصة في أول الفترة\n«c»: لا تأتي أي حصة بعد «اللغة العربية» في نفس الفترة", "DELETE", f"sets/{both}")
        self.assertEqual([*self.sets()], [db.HARD])
        self.assertEqual(len(self.rules()), 13)

    def test_the_hard_sessions_keep_their_name(self):
        row = self.sets()[db.HARD]
        self.assertTrue(row["fixed"])
        body = {"id": row["id"], "name": "x", "subjects": [], "lines": []}
        self.refuses(409, api.KEEP_HARD, "POST", "settings/set", body)
        self.refuses(409, api.KEEP_HARD, "PUT", f"sets/{row['id']}", {"name": "x"})
        self.refuses(409, api.KEEP_HARD, "DELETE", f"sets/{row['id']}")
        before = self.school()
        self.save(db.HARD, row["subjects"], row["lines"], id=row["id"])
        self.assertEqual(self.school(), before)
        self.save(db.HARD, [SPORT], id=row["id"])
        hard = {line["subject_id"] for line in self.ok("GET", "hours")["rows"] if line["hard"]}
        self.assertEqual(hard, {SPORT})

    def test_a_line_added_later(self):
        self.save("x", lines=self.lines(6, 30))
        self.save("some", lines=self.lines(6, 30)[:1])
        new = self.ok("POST", "lines", {"level_id": 1, "subject_id": 6, "label": "", "minutes": 30, "count": 1})["id"]
        other = self.ok("POST", "lines", {"level_id": 1, "subject_id": 6, "label": "", "minutes": 60, "count": 1})["id"]
        self.assertIn(new, self.sets()["x"]["lines"])
        self.assertNotIn(new, self.sets()["some"]["lines"])
        self.assertNotIn(other, self.sets()["x"]["lines"])
        maths = {"level_id": 1, "subject_id": 2, "label": "", "minutes": 60, "count": 1}
        self.ok("POST", "lines", maths | {"hard": 0})  # what he says himself comes first
        self.assertEqual(self.one("SELECT count(*) FROM members WHERE line_id = (SELECT max(id) FROM lines)"), 0)

    def test_the_beginning_has_none_of_his(self):
        self.reset("rules")
        before = self.school()
        self.save("x", [1])
        self.reset("rules")
        self.assertEqual(self.school(), before)


class Kinds(Settings):
    def test_add_and_remove(self):
        kind = self.ok("POST", "kinds", {"name": "أستاذ الموسيقى", "homeroom": 0})
        self.assertEqual(self.rules()["يوم راحة في الأسبوع لأستاذ الموسيقى"], "off")
        self.assertEqual(self.rules()["ساعات موزعة على الأيام وبلا وقت فارغ لأستاذ الموسيقى"], "preferred")
        self.assertEqual(self.ok("GET", "settings/kinds")["rows"][-1],
                         {"id": kind["id"], "name": "أستاذ الموسيقى", "homeroom": 0, "teachers": "", "subjects": ""})
        self.asks("حذف أستاذ الموسيقى؟", "DELETE", f"kinds/{kind['id']}")

    def test_one_group_each_has_no_free_day(self):
        row = self.ok("PUT", "kinds/2", {"homeroom": 1})
        self.assertEqual((row["homeroom"], row["free_day"], row["no_holes"]), (1, "off", "off"))
        self.assertNotIn("يوم راحة في الأسبوع لأستاذ التربية البدنية", self.rules())
        self.ok("PUT", "kinds/2", {"free_afternoon": "strict"})
        self.assertEqual(self.ok("PUT", "kinds/2", {"homeroom": 0})["free_afternoon"], "off")  # its rule is not on the page any more

    def test_one_type_with_one_group_stays(self):
        self.refuses(409, api.LAST_HOMEROOM, "PUT", "kinds/1", {"homeroom": 0})
        self.assertEqual(self.one("SELECT homeroom FROM kinds WHERE id = 1"), 1)


class School(Settings):
    def test_values(self):
        self.ok("PUT", "school/name", {"value": "مدرسة الأمل"})
        self.ok("PUT", "school/director", {"value": "سمير التجريبي"})
        school = self.ok("GET", "sheets")["school"]
        self.assertEqual((school["name"], school["director"]), ("مدرسة الأمل", "سمير التجريبي"))
        self.refuses(409, api.NO_SCHOOL_NAME, "PUT", "school/name", {"value": "  "})
        for wrong in ("", "abc", "9", "3601", "٦٠", 60.5, None):
            self.refuses(409, api.NOT_SECONDS, "PUT", "school/solver_seconds", {"value": wrong})
        self.ok("PUT", "school/solver_seconds", {"value": "120"})

    def test_an_empty_word_puts_the_first_one_back(self):
        self.ok("PUT", "school/word_total", {"value": "الكل"})
        self.assertEqual(self.ok("PUT", "school/word_total", {"value": "  "})["value"], "المجموع")
        self.assertEqual(self.ok("PUT", "school/director", {"value": ""})["value"], "")

    def test_new_season(self):
        self.session()
        with self.db:
            self.db.execute("UPDATE sessions SET locked = 1")
            self.db.execute("""INSERT INTO lines (level_id, subject_id, minutes, count)
                               VALUES (NULL, 1, 60, 1)""")
        before = self.school()
        lines = self.one("SELECT count(*) FROM lines WHERE level_id IS NOT NULL")
        self.asks(settings.SEASON.format(year="2027/2028"), "POST", "settings/season", {})
        after = self.school()
        self.assertEqual({t for t in after if after[t] != before[t]}, {"school", "lines", "sessions"})
        self.assertEqual(self.one("SELECT count(*) FROM lines"), lines)
        self.assertEqual(self.one("SELECT count(*) FROM sessions"), 0)
        self.assertEqual(self.one("SELECT value FROM school WHERE key = 'year'"), "2027/2028")
        copy, = (db.path().parent / "copies").iterdir()  # the question makes none
        with closing(sqlite3.connect(copy)) as con:
            self.assertEqual(con.execute("SELECT count(*), max(locked) FROM sessions").fetchone(), (1, 1))
            self.assertEqual(con.execute("SELECT value FROM school WHERE key = 'year'").fetchone()[0], "2026/2027")

    def test_no_new_season(self):
        with mock.patch.object(self.server.generator, "running", return_value=True):
            self.refuses(409, settings.BUSY, "POST", "settings/season", {})
        self.ok("PUT", "school/year", {"value": ""})
        self.refuses(409, settings.NO_YEAR, "POST", "settings/season", {})

    def test_nothing_changes_without_a_copy(self):
        self.session()
        before = self.school()
        (db.path().parent / "copies").write_text("a file in the place of the folder", encoding="utf-8")
        with mock.patch("traceback.print_exc"):
            for path, body in (("season", {}), ("reset", {"page": "hours"})):
                self.assertEqual(self.call("POST", f"settings/{path}?sure=1", body)[0], 500)
        self.assertEqual(self.school(), before)


class Reset(Settings):
    def test_nothing_to_do(self):
        self.session()
        before = self.school()
        for page in settings.RESET:
            self.reset(page)
            self.assertEqual(self.school(), before, page)
        self.assertEqual(self.call("POST", "settings/reset", {"page": "groups"})[0], 400)

    def test_every_page_goes_back(self):
        line = self.session()
        before = self.school()
        with self.db:
            for sql in (
                # hours: other values, a line changed, one more, a level and a subject added
                "UPDATE subjects SET name = 'x', color = '#ffffff', max_per_day = 5, kind_id = 2 WHERE id = 1",
                "UPDATE levels SET name = 'z', pos = 9, has_timetable = 1 WHERE id = 6",
                f"DELETE FROM lines WHERE id = {line} + 1",
                "UPDATE lines SET minutes = 45 WHERE level_id = 3",
                "INSERT INTO lines (level_id, subject_id, minutes, count) VALUES (2, 3, 30, 2)",
                "INSERT INTO levels (name, pos) VALUES ('new', 7)",
                "INSERT INTO subjects (name, short, color, kind_id) VALUES ('new', '', '#ffffff', 1)",
                # times
                "UPDATE blocks SET start = start + 5 WHERE level_id = 4",
                "DELETE FROM blocks WHERE level_id = 5",
                "UPDATE days SET active = 0, name = 'd', pos = 8 WHERE id = 5",
                "INSERT INTO days (name, pos) VALUES ('new', 0)",
                "INSERT INTO blocks (level_id, shift_id, day_id, period, start, end) SELECT 1, 1, max(id), 1, 0, 60 FROM days",
                "INSERT INTO shifts (name, pos) VALUES ('new', 0)",
                # rules
                "UPDATE kinds SET name = 'k', free_day = 'off', no_holes = 'off' WHERE id = 3",
                "INSERT INTO kinds (name) VALUES ('new')",
                "UPDATE rules SET mode = 'off' WHERE subject_a = 9",
                "DELETE FROM rules WHERE type = 'not_same_day'",
                "INSERT INTO rules (type, mode, subject_a, subject_b) VALUES ('together', 'strict', 1, 2)",
                "DELETE FROM members WHERE line_id IN (SELECT id FROM lines WHERE level_id = 4)",
                # school
                "UPDATE school SET value = 'other' WHERE key NOT IN ('year', 'name') AND value <> ''",
            ):
                self.db.execute(sql)
        for page in settings.RESET:
            self.reset(page)
        after = self.school()
        for table in before:
            self.assertEqual(after[table], before[table], table)
        self.assertEqual(self.one("SELECT line_id FROM sessions"), line)

    def test_the_names_of_his_school_stay(self):
        names = {"name": "مدرسة الأمل", "directorate": "التجربة", "district": "1", "director": "سمير التجريبي"}
        for key, value in names.items():
            self.ok("PUT", f"school/{key}", {"value": value})
        self.reset("school")
        self.assertEqual({row["key"]: row["value"] for row in self.ok("GET", "school") if row["key"] in names}, names)

    def test_removed_rows_come_back(self):
        """A level without groups, a language with its rule and its type, a day and a shift."""
        before = self.school()
        with self.db:
            for sql in ("DELETE FROM groups WHERE level_id = 5 OR shift_id = 3", "DELETE FROM teachers WHERE kind_id = 4",
                        "DELETE FROM levels WHERE id = 5", "DELETE FROM lines WHERE subject_id = 11",
                        "DELETE FROM subjects WHERE id = 11", "DELETE FROM kinds WHERE id = 4",
                        "DELETE FROM shifts WHERE id = 3", "DELETE FROM blocks WHERE day_id = 2", "DELETE FROM days WHERE id = 2"):
                self.db.execute(sql)
        for page in ("hours", "times", "rules"):
            self.reset(page)
        after = self.school()
        self.assertEqual({t for t in before if before[t] != after[t]}, {"groups", "teachers", "links"})

    def test_what_is_in_use_stays(self):
        with self.db:
            for sql in ("INSERT INTO kinds (id, name, free_day) VALUES (20, 'mine', 'strict')",
                        "INSERT INTO teachers (name, kind_id) VALUES ('t', 20)",
                        "INSERT INTO levels (id, name, pos) VALUES (20, 'mine', 0)",
                        "INSERT INTO shifts (id, name, pos) VALUES (20, 'mine', 0)",
                        "INSERT INTO groups (level_id, name, shift_id) VALUES (20, 'g', 20)",
                        "INSERT INTO subjects (id, name, short, color, kind_id) VALUES (20, 'mine', '', '#ffffff', 20)",
                        "INSERT INTO lines (level_id, subject_id, minutes, count) VALUES (20, 20, 60, 3)"):
                self.db.execute(sql)
        for page in settings.RESET:
            self.reset(page)
        self.assertEqual(self.one("SELECT count(*) FROM lines WHERE level_id = 20"), 1)
        for table in ("kinds", "levels", "shifts", "subjects"):
            self.assertEqual(self.one(f"SELECT name FROM {table} WHERE id = 20"), "mine", table)
        self.assertEqual([r["id"] for r in self.db.execute("SELECT id FROM levels ORDER BY pos")][-1], 20)

    def test_a_row_with_a_name_or_a_number_of_the_beginning(self):
        with self.db:  # he removed French, then wrote it again; its old number now belongs to another subject
            self.db.execute("DELETE FROM lines WHERE subject_id = 10")
            self.db.execute("DELETE FROM subjects WHERE id = 10")
            self.db.execute("INSERT INTO subjects (id, name, short, color, kind_id) VALUES (30, 'اللغة الفرنسية', '', '#ffffff', 1)")
        self.reset("hours")
        self.reset("rules")
        self.assertEqual(self.one("SELECT kind_id FROM subjects WHERE id = 30"), 3)
        self.assertEqual(self.one("SELECT count(*) FROM lines WHERE subject_id = 30"), 2)
        self.assertEqual(self.one("SELECT subject_a FROM rules WHERE type = 'not_same_day'"), 30)


class Timetable(Case):
    """With the starting values: the rules that he can choose really lead the solver."""

    def make(self, *changes):
        assign.assign(self.db, save=True)
        with self.db:
            for sql in changes:
                self.db.execute(sql)
        data = solve.read(self.db)
        sessions, _ = solve.Run(data, seconds=60).timetable()
        solve.save(self.db, data, sessions)

    def test_strict_alternation_and_science_at_the_edge(self):
        self.make("UPDATE rules SET mode = 'strict' WHERE type = 'not_next_day'",
                  f"INSERT INTO rules (type, mode, subject_a, choice) VALUES ('place', 'strict', {SCIENCE}, 'either')")
        self.assertEqual([b for b in check(self.db) if b.mode == "strict" or b.rule == "not_next_day"], [])
        # What the window of a new rule says about this timetable.
        body = {"type": "place", "choice": "either", "levels": [1, 2, 3, 4, 5]}
        with closing(db.connect()) as con:
            self.assertEqual(settings._try_rule(con, body | {"id": self.one("SELECT max(id) FROM rules"), "subject_a": SCIENCE}, False)["now"],
                             settings.IS_KEPT)
            body |= {"type": "days", "choice": "", "subject_a": SPORT, "days": [1, 2, 3]}
            wrong = self.one(f"""SELECT count(*) FROM sessions s JOIN lines n ON n.id = s.line_id
                                 WHERE n.subject_id = {SPORT} AND s.day_id > 3""")
            tried = settings._try_rule(con, body, False)
        self.assertIn(api.counted(wrong, "places", after_in=True), tried["now"])
        self.assertFalse(tried["isKept"])
