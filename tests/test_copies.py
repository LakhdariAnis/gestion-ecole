import json
import sqlite3
from contextlib import closing
from datetime import datetime
from unittest import mock

from ecole import __main__ as program
from ecole import copies, db, generate, settings, teachers_file
from tests.test_check import Tiny
from tests.test_db import Case
from tests.test_main import Start
from tests.test_server import Web


def names():
    return [db.COPY.fullmatch(f.name)[2] for f in db.copies()]


def folder():
    return db.path().parent / "copies"


class Make(Case):
    def at(self, *when):
        clock = mock.patch.object(db, "datetime", **{"now.return_value": datetime(*when)})
        with clock:
            db.copy("day")

    def test_keeps_the_last_30_and_one_per_month(self):
        for month in (1, 2, 3):
            for day in range(1, 21):
                self.at(2026, month, day, 8, 0)
        found = [f.name[6:16] for f in db.copies()]
        self.assertEqual(found, [f"2026-03-{d:02}" for d in range(20, 0, -1)]
                         + [f"2026-02-{d:02}" for d in range(20, 10, -1)] + ["2026-01-20"])
        self.at(2010, 1, 1, 0, 0)  # the clock of the PC is wrong: the new copy stays
        self.assertEqual(db.copies()[-1].name[6:16], "2010-01-01")

    def test_same_second_never_writes_over_a_copy(self):
        for _ in range(3):
            self.at(2026, 1, 1, 8, 0)
        self.assertEqual([f.name[17:23] for f in db.copies()], ["080002", "080001", "080000"])

    def test_other_files_are_not_touched(self):
        folder().mkdir()
        (folder() / "ecole-2020-01-01-080000-day.part").write_bytes(b"half")
        (folder() / "mine.db").write_bytes(b"x")
        db.copy("day")
        self.assertEqual(len(db.copies()), 1)
        self.assertEqual(len(list(folder().iterdir())), 2)
        self.assertTrue((folder() / "mine.db").exists())

    def test_one_per_day_at_the_start(self):
        copies.start()
        db.copy("generate")
        copies.start()
        self.assertEqual(names(), ["generate", "day"])

    def test_starts_without_a_place_for_copies(self):
        folder().write_text("a file in the place of the folder", encoding="utf-8")
        with mock.patch("traceback.print_exc") as said:
            copies.start()
        said.assert_called_once()

    def test_import_makes_one(self):
        teachers_file.save([{"name": "أستاذ جديد", "kind_id": 1, "replaces": None}])
        self.assertEqual(names(), ["import"])
        with closing(copies.read(db.copies()[0].read_bytes())) as old:
            self.assertIsNone(old.execute("SELECT 1 FROM teachers WHERE name = 'أستاذ جديد'").fetchone())

    def test_every_copy_has_a_reason_in_words(self):
        for name in ("day", "generate", "previous", "import", "season", "reset-hours", "restore", "open", "saved", "v3"):
            db.copy(name)
        rows = copies.answer("GET", [], None, False)["rows"]
        self.assertEqual([r["reason"] for r in reversed(rows)],
                         [copies.REASONS[n] for n in ("day", "generate", "previous", "import", "season", "reset", "restore",
                                                      "open", "saved", "v")])


class GoBack(Web):
    def name(self):
        return self.one("SELECT value FROM school WHERE key = 'name'")

    def rename(self, name):
        with self.db:
            self.db.execute("UPDATE school SET value = ? WHERE key = 'name'", [name])

    def send(self, raw, sure=""):
        answer, data = self.raw("POST", "/api/copies/open" + sure, raw, {"Content-Type": "application/octet-stream"})
        return answer.status, json.loads(data)

    def test_restore_asks_and_keeps_the_present_state(self):
        self.rename("قبل")
        db.copy("day")
        self.rename("بعد")
        row, = self.call("GET", "copies")[1]["rows"]
        when = f"{'/'.join(reversed(row['date'].split('-')))} على {row['time']}"
        self.asks(copies.RESTORE.format(when=when) + copies.KEEPS, "POST", "copies/restore", {"file": row["file"]})
        self.assertEqual(self.name(), "قبل")
        self.assertEqual(names(), ["restore", "day"])
        self.call("POST", "copies/restore?sure=1", {"file": db.copies()[0].name})
        self.assertEqual(self.name(), "بعد")

    def test_restore_of_the_oldest_copy_that_the_new_one_pushes_out(self):
        self.rename("الأقدم")
        with mock.patch.object(db, "KEPT", 2):
            for _ in range(2):
                db.copy("day")
            self.rename("بعد")
            self.call("POST", "copies/restore?sure=1", {"file": db.copies()[-1].name})
        self.assertEqual(self.name(), "الأقدم")

    def test_restore_refuses(self):
        db.copy("day")
        db.copies()[0].write_bytes(b"x" * 5000)
        before = list(self.db.iterdump())
        self.refuses(409, copies.BAD_COPY, "POST", "copies/restore", {"file": db.copies()[0].name})
        self.refuses(404, copies.GONE, "POST", "copies/restore", {"file": "../ecole.db"})
        self.refuses(404, copies.api.UNKNOWN, "POST", "copies/new", {})  # the school is not lost
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(names(), ["day"])

    def test_not_while_a_timetable_is_made(self):
        with mock.patch.object(self.server.generator, "running", return_value=True):
            for path in ("copies/restore", "copies/open", "copies/previous"):
                self.refuses(409, settings.BUSY, "POST", path, {})

    def test_save_elsewhere_and_open(self):
        self.rename("مدرسة الاختبار")
        answer, raw = self.raw("GET", "/api/copies/file")
        self.assertIn("attachment", answer.headers["Content-Disposition"])
        self.rename("بعد")
        status, data = self.send(raw)
        self.assertEqual(status, 409)
        self.assertIn("مدرسة الاختبار", data["question"])
        self.assertEqual(self.name(), "بعد")
        self.assertEqual(self.send(raw, "?sure=1"), (200, {}))
        self.assertEqual(self.name(), "مدرسة الاختبار")
        self.assertEqual(names(), ["open"])

    def test_wrong_files(self):
        good = copies.save_elsewhere()

        def made(*statements, start=b""):
            with closing(sqlite3.connect(":memory:", autocommit=True)) as con:
                if start:
                    con.deserialize(start)
                for sql in statements:
                    con.execute(sql)
                return con.serialize()

        before = list(self.db.iterdump())
        for title, raw, sentence in (
            ("text", b"name;type", copies.WRONG_FILE),
            ("excel", b"PK\3\4" + b"x" * 9000, copies.WRONG_FILE),
            ("half", good[:len(good) // 2], copies.WRONG_FILE),
            ("damaged", good[:8192] + b"\xff" * 8192 + good[16384:], copies.WRONG_FILE),
            ("other program", made("CREATE TABLE songs (id)", "PRAGMA user_version = 3"), copies.WRONG_FILE),
            ("other newer program", made("CREATE TABLE songs (id)", "PRAGMA user_version = 99"), copies.WRONG_FILE),
            ("empty database", made("VACUUM"), copies.WRONG_FILE),
            ("no version", made("PRAGMA user_version = 0", start=good), copies.WRONG_FILE),
            ("a table is missing", made("DROP TABLE blocks", start=good), copies.WRONG_FILE),
            ("wrong version", made("PRAGMA user_version = 2", start=good), copies.WRONG_FILE),
            ("newer", made(f"PRAGMA user_version = {db.VERSION + 1}", start=good), copies.NEWER_FILE),
        ):
            with self.subTest(title):
                self.assertEqual(self.send(raw, "?sure=1"), (409, {"error": sentence}))
        with mock.patch.object(copies, "MAX_FILE", 10):
            self.assertEqual(self.send(b"x" * 11), (413, {"error": copies.TOO_BIG}))
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(names(), [])


class Previous(Tiny, Web):
    def make(self, sessions):
        with closing(db.connect()) as con:
            generate.save(con, generate.read(con), sessions)

    def rows(self):
        return [tuple(r) for r in self.db.execute("SELECT group_id, line_id, day_id, start, minutes FROM sessions ORDER BY 1, 2, 3, 4")]

    def offered(self):
        return self.call("GET", "generate")[1]["previous"]

    def setUp(self):
        super().setUp()
        self.by_hand()
        self.first = self.rows()
        self.change("DELETE FROM sessions", "INSERT INTO school VALUES ('search_minutes', '10')")
        self.make(self.first)
        self.assertFalse(self.offered())  # there was none before
        days = {1: 3, 3: 1, 2: 2}
        self.second = sorted((g, line, days[day], start, minutes) for g, line, day, start, minutes in self.first)
        self.make(self.second)
        self.assertEqual(self.rows(), self.second)

    def test_only_the_timetable_goes_back(self):
        self.assertTrue(self.offered())
        self.change("UPDATE teachers SET name = 'Later' WHERE id = 1")
        when = copies._when(db.copies()[0])
        self.asks(copies.PREVIOUS.format(when=when), "POST", "copies/previous", {})
        self.assertEqual(self.rows(), self.first)
        self.assertEqual(self.one("SELECT name FROM teachers WHERE id = 1"), "Later")
        self.assertEqual(names(), ["previous", "generate", "generate"])
        self.assertFalse(self.offered())
        self.refuses(409, copies.NO_PREVIOUS, "POST", "copies/previous", {})
        self.call("POST", "copies/restore?sure=1", {"file": db.copies()[0].name})
        self.assertEqual(self.rows(), self.second)

    def test_the_order_comes_back_with_a_copy_only(self):
        self.order("strict", [], {11: 2})
        before = self.orders()
        db.copy("day")
        self.change("UPDATE lines SET count = 1 WHERE id = 11", "UPDATE orders SET mode = 'off'")
        after = self.orders()
        self.assertEqual(after[0][2:4], ("off", [{11: 1}]))
        self.assertEqual(self.call("POST", "copies/previous?sure=1", {}), (200, {}))
        self.assertEqual((self.rows(), self.orders()), (self.first, after))
        self.assertEqual(self.call("POST", "copies/restore?sure=1", {"file": next(f.name for f in db.copies() if "-day" in f.name)}), (200, {}))
        self.assertEqual((self.rows(), self.orders()), (self.second, before))

    def test_a_removed_line_comes_back_with_its_sessions(self):
        self.change("DELETE FROM sessions")
        for sql in ("INSERT INTO lines (id, subject_id, minutes, count) VALUES (99, 1, 50, 1)",
                    "INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (1, 99, 1, 500, 50)"):
            self.change(sql)
        self.make(self.first)
        self.assertEqual(self.one("SELECT count(*) FROM lines WHERE id = 99"), 0)
        self.assertEqual(self.call("POST", "copies/previous?sure=1", {}), (200, {}))
        self.assertEqual(self.rows(), [(1, 99, 1, 500, 50)])

    def test_refuses_when_the_groups_changed(self):
        self.change("DELETE FROM groups WHERE id = 2")
        before = self.rows()
        self.refuses(409, copies.CHANGED, "POST", "copies/previous?sure=1", {})
        self.assertEqual(self.rows(), before)

    def test_a_refused_timetable_makes_no_copy(self):
        with self.assertRaises(generate.Stopped):
            self.make(self.first[:3])
        self.assertEqual(names(), ["generate"] * 2)


class Damaged(Start, Web):
    def setUp(self):
        super().setUp()
        with self.db:
            self.db.execute("UPDATE school SET value = 'مدرستي' WHERE key = 'name'")

    def damage(self):
        self.db.close()
        raw = db.path().read_bytes()
        db.path().write_bytes(raw[:8192] + b"\xff" * 8192 + raw[16384:])

    def is_lost(self):
        """The program opens, but every page leads to the copies."""
        self.assertIsNone(self.run_main())
        with mock.patch("traceback.print_exc"):
            status, data = self.call("GET", "home")
            self.assertEqual((status, data["broken"]), (503, True))
            data = self.call("GET", "copies")[1]
        self.assertTrue(data["broken"])
        return data

    def test_damaged_file_offers_the_last_good_copy(self):
        db.copy("day")
        good = db.copies()[0].name
        db.copy("generate")
        db.copies()[0].write_bytes(b"damaged too")
        self.damage()
        damaged = db.path().read_bytes()
        data = self.is_lost()
        self.assertEqual((data["last"], len(data["rows"])), (good, 2))
        aside, = db.path().parent.glob("broken-*.db")
        self.assertEqual(aside.read_bytes(), damaged)
        self.assertIn("question", self.call("POST", "copies/restore", {"file": good})[1])
        self.assertEqual(self.call("POST", "copies/restore?sure=1", {"file": good}), (200, {}))
        self.assertEqual(self.call("GET", "home")[1]["name"], "مدرستي")
        self.assertIsNone(self.run_main())
        self.assertFalse(self.call("GET", "copies")[1]["broken"])

    def test_not_a_database_and_no_copy(self):
        self.db.close()
        db.path().write_bytes(b"x" * 5000)
        self.assertIsNone(self.is_lost()["last"])
        self.is_lost()  # also at the next start: no empty school in silence
        self.assertEqual(self.call("POST", "copies/new", {}), (409, {"question": copies.NEW}))
        self.assertEqual(self.call("POST", "copies/new?sure=1", {}), (200, {}))
        self.assertEqual(self.call("GET", "home")[0], 200)

    def test_lost_file(self):
        db.copy("day")
        self.db.close()
        db.path().unlink()
        self.assertEqual(self.is_lost()["last"], db.copies()[0].name)

    def test_file_that_cannot_be_read_now_stays_where_it_is(self):
        with mock.patch.object(copies.db, "examine", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.assertEqual(self.run_main(), program.FAILED)
        self.assertTrue(db.path().exists())
        self.assertEqual(list(db.path().parent.glob("broken-*")), [])


del Start  # its own tests run in test_main.py
