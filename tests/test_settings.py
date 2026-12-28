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
