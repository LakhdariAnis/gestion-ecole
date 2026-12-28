import sqlite3
from contextlib import closing
from unittest import mock

from ecole import api, assign, db, settings, solve, wording
from ecole.check import check
from tests.test_db import Case
from tests.test_server import Web

SCIENCE, SPORT, FRENCH, ENGLISH = 4, 9, 10, 11
HARD = wording.sentence("part", "first", db.HARD)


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
        self.assertEqual((len(after), set(after.values())), (13, {"off"}))  # a rule that is off can come back

    def test_hard_sessions_go_back_with_the_rules_only(self):
        rule = next(r for r in self.ok("GET", "settings/rules")["rules"] if r["sentence"] == HARD)
        self.assertFalse(rule["removable"])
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

    def test_add_and_remove(self):
        sentence = "«التربية العلمية والتكنولوجية»: كل حصة في أول الفترة أو آخرها"
        rule = self.ok("POST", "rules", {"type": "place", "mode": "strict", "subject_a": SCIENCE, "choice": "either"})
        self.assertEqual(self.rules()[sentence], "strict")
        self.assertEqual([s["id"] for s in self.ok("GET", "settings/rules")["subjects"] if s["has_place"]],
                         [SCIENCE, SPORT, FRENCH, ENGLISH])
        self.asks(f"حذف القاعدة: {sentence}؟", "DELETE", f"rules/{rule['id']}")
        self.assertNotIn(sentence, self.rules())
        for type in ("not_same_day", "not_next_day"):
            self.refuses(409, api.SAME_RULE, "POST", "rules",
                         {"type": type, "mode": "strict", "subject_a": ENGLISH, "subject_b": FRENCH})
        self.asks("حذف القاعدة: «اللغة الفرنسية» و«اللغة الإنجليزية»: لا تجتمع حصصهما في نفس اليوم؟", "DELETE", "rules/5")
        self.assertEqual(len(self.rules()), 12)


class Sets(Settings):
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
                "UPDATE school SET value = 'other' WHERE key <> 'year'",
            ):
                self.db.execute(sql)
        for page in settings.RESET:
            self.reset(page)
        after = self.school()
        for table in before:
            self.assertEqual(after[table], before[table], table)
        self.assertEqual(self.one("SELECT line_id FROM sessions"), line)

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
