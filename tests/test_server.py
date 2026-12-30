import errno
import http.client
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from ecole import api, assign, db, stages
from ecole.__main__ import start
from ecole.server import HOST, Server
from tests.test_db import Case


class Web(Case):
    def setUp(self):
        super().setUp()
        with self.db:
            self.db.execute("UPDATE school SET value = 'مدرسة التجربة' WHERE key = 'name'")
        self.server = self.serve(Server(0))
        self.port = self.server.server_port

    def serve(self, server):
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def raw(self, method, path, body=None, headers=None):
        con = http.client.HTTPConnection(HOST, self.port, timeout=10)
        self.addCleanup(con.close)
        con.request(method, path, body, headers or {})
        answer = con.getresponse()
        return answer, answer.read()

    def call(self, method, path, body=None):
        headers = {"Content-Type": "application/json"} if body is not None else {}
        answer, raw = self.raw(method, "/api/" + path, json.dumps(body) if body is not None else None, headers)
        return answer.status, json.loads(raw)

    def refuses(self, status, sentence, method, path, body=None):
        self.assertEqual(self.call(method, path, body), (status, {"error": sentence}))

    def asks(self, question, method, path, body=None):
        """The call is not done before the director says yes."""
        before = list(self.db.iterdump())
        self.assertEqual(self.call(method, path, body), (409, {"question": question}))
        self.assertEqual(list(self.db.iterdump()), before)
        status, data = self.call(method, path + "?sure=1", body)
        self.assertEqual(status, 200, data)
        return data


class Data(Web):
    def test_read(self):
        for table in api.TABLES:
            status, rows = self.call("GET", table)
            self.assertEqual(status, 200)
            self.assertEqual(len(rows), self.one(f"SELECT count(*) FROM {table}"), table)
        levels = self.call("GET", "levels")[1]
        self.assertEqual([row["pos"] for row in levels], sorted(row["pos"] for row in levels))
        self.assertEqual(levels[0], {"id": 6, "name": "التحضيري", "pos": 1, "has_timetable": 0})

    def test_disk_that_takes_nothing(self):
        full = sqlite3.OperationalError("database or disk is full")
        full.sqlite_errorcode = sqlite3.SQLITE_FULL
        locked = sqlite3.OperationalError("readonly")
        locked.sqlite_errorcode = sqlite3.SQLITE_READONLY_DIRECTORY
        for error, sentence in ((full, api.DISK_FULL), (locked, api.READ_ONLY),
                                (OSError(errno.ENOSPC, ""), api.DISK_FULL), (OSError(errno.EROFS, ""), api.READ_ONLY)):
            with mock.patch("traceback.print_exc"), mock.patch.object(api, "answer", side_effect=error):
                self.refuses(507, sentence, "POST", "rooms", {"name": "المكتبة"})
        with mock.patch("traceback.print_exc"), mock.patch.object(api, "answer", side_effect=OSError(errno.EIO, "")):
            self.assertEqual(self.call("GET", "rooms")[0], 500)

    def test_add_change_delete(self):
        status, room = self.call("POST", "rooms", {"name": "  المكتبة "})
        self.assertEqual((status, room["name"]), (200, "المكتبة"))
        path = f"rooms/{room['id']}"
        self.assertEqual(self.call("PUT", path, {**room, "name": "المخبر"}), (200, {**room, "name": "المخبر"}))
        self.assertEqual(self.one("SELECT name FROM rooms WHERE id = ?", room["id"]), "المخبر")
        self.asks("حذف المخبر؟", "DELETE", path)
        self.assertEqual(self.one("SELECT count(*) FROM rooms WHERE id = ?", room["id"]), 0)
        self.refuses(404, api.GONE, "DELETE", path)
        self.refuses(404, api.GONE, "PUT", path, {"name": "المخبر"})

    def test_rows_with_other_keys(self):
        self.assertEqual(self.call("PUT", "school/name", {"value": "مدرسة"})[1], {"key": "name", "value": "مدرسة"})
        teacher = self.one("SELECT min(id) FROM teachers WHERE kind_id = 2")
        link = {"group_id": 5, "kind_id": 2, "teacher_id": teacher, "fixed": 0}
        self.assertEqual(self.call("POST", "links", link), (200, link))
        self.assertEqual(self.call("PUT", "links/5-2", {"fixed": 1}), (200, {**link, "fixed": 1}))
        self.assertEqual(self.one("SELECT sum(fixed) FROM links"), 1)
        self.assertEqual(self.call("DELETE", "links/5-2"), (200, {}))
        self.assertEqual(self.one("SELECT count(*) FROM links"), 24)
        self.refuses(404, api.GONE, "DELETE", "links/5")

    def test_refused_delete(self):
        self.refuses(409, "لا يمكن حذف هذا المستوى لأن فيه 4 أفواج. احذف الأفواج أولا.", "DELETE", "levels/1")
        self.db.execute("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (5, 1, 1, 480, 60)")
        self.db.commit()
        for table in api.IN_USE:
            before = self.one(f"SELECT count(*) FROM {table}")
            status, data = self.call("DELETE", f"{table}/1")
            self.assertEqual(status, 409, table)
            self.assertTrue(data["error"].startswith("لا يمكن حذف"), data)
            self.assertEqual(self.one(f"SELECT count(*) FROM {table}"), before)

    def test_every_use_in_the_schema_has_a_sentence(self):
        uses = {(key["table"], table, key["from"]) for table in (*api.TABLES, "sessions", "rule_days")
                for key in self.db.execute(f"PRAGMA foreign_key_list({table})") if key["on_delete"] != "CASCADE"}
        # A link needs a teacher of its type, so the sentence about the teachers comes first.
        uses -= {("kinds", "links", "kind_id"), ("teachers", "links", "kind_id")}
        # These are not refused: the page asks, and the groups are freed.
        uses -= {("teachers", "links", "teacher_id"), ("rooms", "groups", "room_id")}
        # A removed line with sessions leaves its level: tests/test_hours.py.
        uses -= {("lines", "sessions", "line_id")}
        self.assertEqual(uses, {(table, user, column) for table, rows in api.IN_USE.items() for user, column, _ in rows})

    def test_refused_save(self):
        block = {"level_id": 1, "shift_id": 1, "day_id": 3, "period": 2}
        for table, row, part in (
            ("rooms", {"name": "  "}, "الاسم فارغ"),
            ("rooms", {"name": None}, "الاسم فارغ"),
            ("rooms", {"name": "الحجرة 1"}, "موجود من قبل"),
            ("blocks", {**block, "start": 500, "end": 700}, "يتداخل"),
            ("blocks", {**block, "start": 900, "end": 800}, "وقت النهاية"),
            ("lines", {"level_id": 1, "subject_id": 1, "minutes": 60, "count": 0}, "أكبر من 0"),
            ("groups", {"level_id": 99, "name": "ه", "shift_id": 1}, "لم يعد موجودا"),
            ("groups", {"level_id": "x", "name": "ه", "shift_id": 1}, "ناقصة"),
            ("groups", {"level_id": 1}, "الاسم فارغ"),
        ):
            with self.subTest(table=table, row=row):
                status, data = self.call("POST", table, row)
                self.assertEqual(status, 409)
                self.assertIn(part, data["error"])
        self.refuses(409, api.STALE, "PUT", "teachers/1", {"free_day_id": 99})

    def test_unknown_table(self):
        for method, path in (("GET", "sessions"), ("GET", "sqlite_master"), ("GET", ""), ("GET", "rooms/1"),
                             ("DELETE", "rooms"), ("DELETE", "sessions/1"), ("DELETE", "home")):
            self.refuses(404, api.UNKNOWN, method, path)
        self.refuses(404, api.UNKNOWN, "POST", 'rooms"--', {"name": "س"})
        self.refuses(404, api.UNKNOWN, "POST", "rules", {"type": "place", "mode": "off", "subject_a": 1, "choice": "last"})
        self.refuses(400, api.INCOMPLETE, "PUT", "rules/2", {"choice": "last"})

    def test_unknown_column(self):
        for row in ({"name": "س", "colour": 1}, {'name") --': "س"}, {}):
            self.refuses(400, api.INCOMPLETE, "POST", "rooms", row)
            self.refuses(400, api.INCOMPLETE, "PUT", "rooms/1", row)

    def test_body_that_is_not_a_json_row(self):
        for body in (b"name=x", b"", b"\xff", b"[1]", b"null", b'{"name": ["x"]}', b'{"id": 99999999999999999999}',
                     rb'{"name": "\ud800"}'):
            answer, raw = self.raw("POST", "/api/rooms", body, {"Content-Type": "application/json"})
            self.assertEqual((answer.status, json.loads(raw)), (400, {"error": api.INCOMPLETE}), body)
        answer, _ = self.raw("POST", "/api/rooms", b'{"name": "x"}', {"Content-Type": "text/plain"})
        self.assertEqual(answer.status, 400)
        self.assertEqual(self.one("SELECT count(*) FROM rooms"), 16)

    def test_unexpected_error_is_a_sentence_too(self):
        with mock.patch.object(stages, "home", side_effect=ZeroDivisionError), mock.patch("traceback.print_exc"):
            status, data = self.call("GET", "home")
        self.assertEqual(status, 500)
        self.assertIn("حدث خلل", data["error"])


class People(Web):
    """The pages teachers, groups and rooms."""

    def setUp(self):
        super().setUp()
        with self.db:
            assign.assign(self.db, save=True)
            self.db.execute("""INSERT INTO sessions (group_id, line_id, day_id, start, minutes)
                               SELECT g.id, n.id, 1, 480, n.minutes FROM groups g JOIN lines n USING (level_id)""")

    def rows(self, table):
        return {row["id"]: row for row in self.call("GET", f"list/{table}")[1]["rows"]}

    def test_lists(self):
        teachers, groups, rooms = map(self.rows, ("teachers", "groups", "rooms"))
        self.assertEqual((len(teachers), len(groups), len(rooms)), (31, 24, 16))
        self.assertEqual((teachers[5]["groups"], teachers[5]["hours"]), (["السنة الأولى أ"], "19 سا"))
        self.assertEqual((teachers[1]["groups"], teachers[1]["hours"]), (["التحضيري أ"], ""))
        self.assertEqual([teachers[i]["hours"] for i in (25, 26)], ["17 سا", "17 سا"])
        self.assertEqual(groups[5]["teacher"], teachers[5]["name"])
        self.assertIn("السنة الأولى أ", next(r for r in rooms.values() if r["name"] == groups[5]["room"])["groups"])
        self.refuses(404, api.UNKNOWN, "GET", "list/sessions")

    def test_empty_afternoons(self):
        def shown(*ids):
            teachers = self.rows("teachers")
            return [teachers[i]["afternoon"] for i in ids]
        change = self.db.executescript
        change("UPDATE sessions SET day_id = 4, start = 840 WHERE group_id = 5;"  # single shift
               "DELETE FROM sessions WHERE group_id <> 5")
        self.assertEqual(shown(5), [["الأحد", "الإثنين", "الثلاثاء", "الخميس"]])
        change("DELETE FROM sessions")
        # Known from the times of the group; for the second shift only the timetable can tell; a sport teacher has a day.
        self.assertEqual(shown(1, 5, 21, 7, 25), [["الثلاثاء", "الخميس"]] * 2 + [["الثلاثاء"], None, None])
        change("UPDATE levels SET has_timetable = 0 WHERE id = 1")
        self.assertEqual(shown(7), [[]])

    def test_the_button_and_the_picture_of_the_home_page(self):
        def home():
            data = self.call("GET", "home")[1]
            return data["next"], len(data["week"])
        with self.db:
            self.db.executemany("INSERT INTO looked VALUES (?)", [(stage,) for stage in db.LOOKED])
            self.db.execute("INSERT INTO ready_levels SELECT id FROM levels")
        self.assertEqual(home(), ("generate", 1))  # sessions on one day only, which do not fit the school
        self.assertEqual({*self.call("GET", "home")[1]["week"][0][0]}, {"start", "minutes", "color"})
        for sql, page in (("DELETE FROM sessions", "generate"), ("UPDATE groups SET room_id = NULL WHERE id = 1", "links"),
                          ("DELETE FROM groups", "groups"),
                          ("DELETE FROM rooms", "rooms")):
            self.db.executescript(sql)
            self.assertEqual(home(), (page, 0))

    def test_remove_a_teacher_with_groups(self):
        sessions = self.one("SELECT count(*) FROM sessions")
        name = self.rows("teachers")[5]["name"]
        self.asks(f"حذف {name}؟ يبقى بدون هذا الأستاذ: السنة الأولى أ.", "DELETE", "teachers/5")
        self.assertIsNone(self.rows("groups")[5]["teacher"])
        self.assertEqual(self.one("SELECT count(*) FROM sessions"), sessions)
        self.assertIn("فوج واحد ينقصه أستاذ (السنة الأولى أ).", self.call("GET", "home")[1]["sentence"])

    def test_busy_times(self):
        row = {"teacher_id": 25, "day_id": 6, "start": 480, "end": 720, "mode": "preferred"}
        self.db.execute("INSERT INTO days (id, name, pos) VALUES (6, 'السبت', 9)")
        self.db.commit()
        status, saved = self.call("POST", "busy", row)
        self.assertEqual((status, saved), (200, row | {"id": saved["id"]}))
        self.assertEqual(self.call("PUT", f"busy/{saved['id']}", {"mode": "strict"})[1]["mode"], "strict")
        self.assertEqual(self.call("GET", "busy")[1], [saved | {"mode": "strict"}])
        for wrong in ({"end": 400}, {"mode": "off"}, {"start": "am"}, {"teacher_id": 999}):
            self.assertEqual(self.call("POST", "busy", row | {"day_id": 1} | wrong)[0], 409, wrong)
        self.call("POST", "busy", row | {"teacher_id": 26, "day_id": 1})
        self.assertEqual(self.call("DELETE", "days/6?sure=1")[0], 200)  # a day with nothing but this
        self.assertEqual([r["teacher_id"] for r in self.call("GET", "busy")[1]], [26])
        self.assertEqual(self.call("DELETE", "teachers/26?sure=1")[0], 200)
        self.assertEqual(self.call("GET", "busy")[1], [])

    def test_remove_a_room_that_is_used(self):
        self.db.execute("UPDATE groups SET room_fixed = 1 WHERE id = 1")
        self.db.commit()
        room = self.one("SELECT room_id FROM groups WHERE id = 1")
        name = self.rows("rooms")[room]["name"]
        self.asks(f"حذف {name}؟ يبقى بدون حجرة: التحضيري أ.", "DELETE", f"rooms/{room}")
        self.assertEqual(self.one("SELECT count(*) FROM groups WHERE room_id IS NULL AND NOT room_fixed"), 1)

    def test_remove_a_group_keeps_the_timetable_of_the_others(self):
        others = self.one("SELECT count(*) FROM sessions WHERE group_id <> 5")
        self.asks("حذف فوج السنة الأولى أ؟ يحذف معه توقيته الأسبوعي.", "DELETE", "groups/5")
        self.assertEqual(self.one("SELECT count(*) FROM sessions"), others)
        self.asks("حذف فوج التحضيري أ؟", "DELETE", "groups/1")
        self.assertEqual(self.one("SELECT count(*) FROM teachers"), 31)

    def test_change_the_type_of_a_teacher(self):
        self.call("PUT", "teachers/25", {"free_day_id": 2})
        teacher = self.rows("teachers")[25]
        groups = "، ".join(teacher["groups"])
        saved = self.asks(f"تغيير نوع {teacher['name']}؟ يبقى بدون هذا الأستاذ: {groups}.",
                          "PUT", "teachers/25", {"kind_id": 1})
        self.assertEqual((saved["kind_id"], saved["free_day_id"]), (1, None))  # this type has no free day
        self.assertEqual(self.rows("teachers")[25]["groups"], [])
        self.assertEqual(self.call("PUT", "teachers/25", {"kind_id": 3})[0], 200)  # no groups, no question
        name = {"name": "أستاذ جديد", "kind_id": 1, "free_day_id": 2}
        self.assertIsNone(self.call("POST", "teachers", name)[1]["free_day_id"])
        # A type that does not exist: nothing is freed.
        self.refuses(409, api.STALE, "PUT", "teachers/26?sure=1", {"kind_id": 99})
        self.assertTrue(self.rows("teachers")[26]["groups"])

    def test_names(self):
        name = self.rows("teachers")[1]["name"]
        question = api.SAME_NAME.format(name=name)
        self.asks(question, "POST", "teachers", {"name": f" {name.replace(' ', '  ')} ", "kind_id": 2})
        self.asks(question, "PUT", "teachers/2", {"name": name})
        self.assertEqual(self.call("PUT", "teachers/2", {"name": name, "kind_id": 1})[0], 200)  # its own name
        for table, row in (("teachers", {"kind_id": 1}), ("groups", {"level_id": 1, "shift_id": 1}), ("rooms", {})):
            status, data = self.call("POST", table, {**row, "name": "  "})
            self.assertEqual((status, data), (409, {"error": "الاسم فارغ. اكتب الاسم ثم احفظ من جديد."}))
        for table, row in (("groups", {"level_id": 1, "shift_id": 1, "name": "أ"}), ("rooms", {"name": "الحجرة  1"})):
            self.refuses(409, "هذا الاسم موجود من قبل. اكتب اسما آخر.", "POST", table, row)


class Home(Web):
    def said(self, stage):
        """What is missing in a stage."""
        return next(s["sentence"] for s in self.call("GET", "stages")[1]["stages"] if s["stage"] == stage)

    def states(self):
        return {s["stage"]: s["state"] for s in self.call("GET", "stages")[1]["stages"]}

    def look(self, **at):
        status, data = self.call("POST", "stages", at)
        self.assertEqual(status, 200, data)
        return data["next"]

    def run_sql(self, sql):
        with self.db:
            self.db.execute(sql)

    def make(self):
        """A timetable, wrong but complete."""
        self.run_sql("""INSERT INTO sessions (group_id, line_id, day_id, start, minutes)
                        SELECT g.id, n.id, 1, 480, n.minutes FROM groups g JOIN lines n USING (level_id)""")

    def test_a_new_school_asks_for_its_name(self):
        self.run_sql("UPDATE school SET value = '' WHERE key = 'name'")
        self.assertEqual(self.states(), dict.fromkeys(stages.STAGES, "todo"))  # nothing is red before he was there
        home = self.call("GET", "home")[1]
        self.assertEqual(home["next"], "school")
        self.assertIn("اسم المؤسسة فارغ", home["sentence"])
        self.assertEqual(self.look(stage="school"), "school")  # it can be left, but it is red
        self.assertEqual(self.states()["school"], "problem")
        self.call("PUT", "school/name", {"value": "مدرسة الأمل"})
        self.assertEqual(self.states()["school"], "done")
        self.assertEqual(self.call("GET", "home")[1]["sentence"], stages.LOOK)

    def test_the_way_to_the_timetable(self):
        for stage in stages.STAGES[:5]:
            self.assertEqual(self.call("GET", "stages")[1]["next"], stage)
            self.look(stage=stage)
        levels = [row[0] for row in self.db.execute("SELECT id FROM levels WHERE has_timetable ORDER BY pos")]
        for level in levels:
            self.assertEqual(self.states()["hours"], "todo")
            self.assertEqual(self.look(level=level), "links" if level == levels[-1] else "hours")
        self.look(level=levels[0])  # twice is the same
        self.assertEqual([level["id"] for level in self.call("GET", "hours")[1]["levels"] if level["ready"]], levels)
        self.assertEqual(self.look(stage="links"), "links")  # red now: rooms and teachers are missing
        with self.db:
            assign.assign(self.db, save=True)
        self.assertEqual(self.call("GET", "stages")[1]["next"], "generate")
        self.look(stage="sheets")
        self.assertEqual((self.states()["generate"], self.states()["sheets"]), ("todo", "todo"))  # nothing to print yet
        self.call("POST", "levels", {"name": "السنة السادسة"})
        self.assertEqual(self.call("GET", "stages")[1]["next"], "hours")  # a new level is not looked at

    def test_red_when_something_breaks_later(self):
        with self.db:
            assign.assign(self.db, save=True)
        self.make()
        with mock.patch.object(stages, "check", return_value=[]):
            self.assertEqual(self.states(), dict.fromkeys(stages.STAGES, "todo") | {"generate": "done"})
            self.assertEqual(self.call("GET", "stages")[1]["next"], "sheets")  # what he skipped does not keep him
            self.call("DELETE", "teachers/5?sure=1")
            self.assertEqual(self.states()["links"], "problem")
            self.assertIn("ينقصه أستاذ (السنة الأولى أ)", self.said("links"))
            self.assertEqual(self.call("GET", "stages")[1]["next"], "links")
        self.assertEqual(self.states()["generate"], "problem")

    def test_wrong_calls(self):
        for body in ({"stage": "hours"}, {"stage": "x"}, {"stage": []}, {"level": "1"}, {"level": 1, "stage": "links"}, {}, [], None):
            self.assertEqual(self.call("POST", "stages", body)[0], 400, body)
        self.refuses(409, api.STALE, "POST", "stages", {"level": 999})
        self.refuses(404, api.UNKNOWN, "DELETE", "stages")
        self.assertEqual(self.one("SELECT (SELECT count(*) FROM looked) + (SELECT count(*) FROM ready_levels)"), 0)

    def test_counts_and_what_is_missing(self):
        self.assertEqual(self.call("GET", "home")[1]["counts"],
                         {"teachers": "31 أستاذا", "groups": "24 فوجا", "rooms": "16 حجرة"})
        self.assertIn("24 فوجا بدون حجرة، و20 فوجا ينقصها أستاذ. الحل", self.said("links"))
        self.run_sql("UPDATE groups SET room_id = 1 WHERE id > 3")
        self.assertIn("3 أفواج بدون حجرة (التحضيري أ، التحضيري ب، التحضيري ج)، و20 فوجا", self.said("links"))
        self.run_sql("UPDATE groups SET room_id = 1")
        self.assertIn("20 فوجا ينقصها أستاذ", self.said("links"))  # preschool needs no shared teacher
        with self.db:
            assign.assign(self.db, save=True)
        self.assertIsNone(self.said("links"))
        self.assertIn("20 فوجا بدون توقيت", self.said("generate"))
        self.make()
        self.assertIn("لم يعد يوافق معلومات المدرسة", self.said("generate"))  # all sessions at the same time
        self.run_sql("DELETE FROM groups")
        self.assertIn("لا توجد أفواج", self.said("groups"))

    def test_arabic_numbers(self):
        self.assertEqual([api.counted(n, "groups") for n in (0, 1, 2, 3, 10, 11, 99, 100, 103)],
                         ["0 أفواج", "فوج واحد", "فوجان", "3 أفواج", "10 أفواج", "11 فوجا", "99 فوجا", "100 فوج",
                          "103 أفواج"])


class Pages(Web):
    def test_files(self):
        for path, kind in (("/", "text/html"), ("/teachers.html", "text/html"), ("/groups.html", "text/html"),
                           ("/rooms.html", "text/html"), ("/settings.html", "text/html"), ("/hours.html", "text/html"),
                           ("/subjects.html", "text/html"), ("/hours.js", "text/javascript"), ("/rules.js", "text/javascript"), ("/sets.js", "text/javascript"), ("/kinds.html", "text/html"), ("/links.html", "text/html"), ("/generate.html", "text/html"), ("/generate.js", "text/javascript"),
                           ("/sheets.html", "text/html"), ("/sheets.js", "text/javascript"), ("/sheets.css", "text/css"),
                           ("/links.js", "text/javascript"), ("/table.js", "text/javascript"), ("/style.css", "text/css"), ("/fonts.css", "text/css"), ("/app.js", "text/javascript")):
            answer, raw = self.raw("GET", path)
            self.assertEqual((answer.status, answer.headers.get_content_type()), (200, kind))
            self.assertTrue(raw)

    def test_other_addresses_lead_home(self):
        for path in ("/nothing.html", "/../db.py", "/..%2fdb.py", "/%2e%2e/db.py"):
            answer, raw = self.raw("GET", path)
            self.assertEqual((answer.status, answer.headers["Location"], raw), (302, "/", b""))

    def test_pages_of_before_lead_to_the_new_place(self):
        for path in ("/rules.html", "/sets.html"):
            self.assertEqual(self.raw("GET", path)[0].headers["Location"], "/hours.html#rules")

    def test_another_host_name_is_refused(self):
        self.assertEqual(self.raw("GET", "/api/teachers", headers={"Host": "evil.example"})[0].status, 403)


class Running(Web):
    def test_second_start_finds_the_first(self):
        self.assertEqual(start([self.port]), (self.port, None))

    def test_port_of_another_program_is_skipped(self):
        other = self.serve(HTTPServer((HOST, 0), BaseHTTPRequestHandler))
        with mock.patch.object(BaseHTTPRequestHandler, "log_message"):
            port, server = start([other.server_port, 0])
        self.addCleanup(server.server_close)
        self.assertEqual(port, 0)

    def test_ends_when_unused(self):
        naps = []

        def nap(seconds):
            naps.append(seconds)
            if len(naps) == 10:
                self.assertEqual(self.call("GET", "ping")[0], 200)

        with mock.patch("ecole.server.time.sleep", nap):
            self.server.wait_until_unused()
        self.assertEqual(sum(naps), 9 * 5 + 5 + 175)  # the call in the 10th nap starts the 3 minutes again

    def test_does_not_end_while_the_solver_runs(self):
        naps = []
        with (mock.patch("ecole.server.time.sleep", naps.append),
              mock.patch.object(self.server.generator, "running", lambda: len(naps) < 100)):
            self.server.wait_until_unused()
        self.assertEqual(sum(naps), 99 * 5 + 180)


class BusyTimes(Web):
    def test_save_and_advice(self):
        group = self.call("POST", "groups", {"level_id": 1, "name": "ص", "shift_id": 1})[1]["id"]
        teacher = self.call("POST", "teachers", {"name": "ت", "kind_id": 1})[1]["id"]
        self.db.execute("INSERT INTO links (group_id, kind_id, teacher_id) VALUES (?, 1, ?)", (group, teacher))
        self.db.commit()
        status, window = self.call("GET", f"busy-times/{teacher}")
        self.assertEqual(status, 200, window)
        day = window["days"][0]["id"]
        body = {"marked": [[day, 0]], "mode": "preferred"}
        self.assertEqual(self.call("PUT", f"busy-times/{teacher}", body), (200, {"message": ""}))
        window = self.call("GET", f"busy-times/{teacher}")[1]
        self.assertEqual((window["marked"], window["mode"]), ([[day, 0]], "preferred"))
        self.assertTrue(next(r for r in self.call("GET", "list/teachers")[1]["rows"] if r["id"] == teacher)["busy"])
        every = [[d["id"], half] for d in window["days"] for half in d["halves"]]
        message = self.call("PUT", f"busy-times/{teacher}", {"marked": every, "mode": "strict"})[1]["message"]
        self.assertIn("لا يوجد من يملأ", message)
        self.refuses(400, api.INCOMPLETE, "PUT", f"busy-times/{teacher}", {"marked": [[day, 5]], "mode": "strict"})
        self.refuses(404, api.GONE, "GET", "busy-times/999")
