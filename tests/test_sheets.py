import subprocess
import tempfile
import unittest
from unittest import mock

from ecole import api, assign, pdf, sheets, solve
from ecole.generate import OLD
from tests.test_check import Tiny
from tests.test_db import YEARS, Case
from tests.test_server import Web


def items(answer, name):
    return {item["name"]: item["sheet"] for head in answer["lists"][name] for item in head["items"]}


def shown(sheet):
    return [p for day in sheet["days"] for p in day["pieces"] if p["type"] == "session"]


class Small(Tiny, Web):
    def setUp(self):
        super().setUp()
        self.by_hand()

    def sheets(self):
        status, answer = self.call("GET", "sheets")
        self.assertEqual(status, 200)
        return answer

    def group(self):
        return self.sheets()["lists"]["groups"][0]["items"][0]["sheet"]

    def pieces(self, day):
        return [(p["type"], p["minutes"], p.get("name")) for p in self.group()["days"][day - 1]["pieces"]]

    def test_group(self):
        answer = self.sheets()
        self.assertEqual((answer["problem"], answer["made"]), (None, True))
        self.assertEqual([(h["name"], [i["name"] for i in h["items"]]) for h in answer["lists"]["groups"]],
                         [("Red", ["A", "B"]), ("Blue", ["A"])])
        sheet = self.group()
        self.assertEqual((sheet["title"], sheet["level"], sheet["shift"], sheet["teacher"]),
                         ("لRed A", "Red", "Early", "Teacher 1"))
        self.assertEqual([day["name"] for day in sheet["days"]], ["Uno", "Due", "Tre"])
        self.assertEqual(self.pieces(1), [("session", 50, "Greek"), ("session", 50, "Calc"), ("break", 10, None),
                                          ("session", 50, "Read"), ("session", 50, "Calc")])
        self.assertEqual((sheet["usual"], sheet["width"], sheet["gaps"]),
                         ([{"text": "من 8:20 إلى 11:50", "minutes": 210}], 210, 0))
        self.assertEqual([day["band"] for day in sheet["days"]], [None] * 3)
        self.assertEqual({row["name"]: row["count"] for row in sheet["table"]},
                         {"Calc": 4, "Read": 4, "Music": 1, "Greek": 2, "Latin": 1})

    @unittest.skipUnless(pdf.find_browser(), "no Edge or Chromium here")
    def test_words(self):
        """The real pages, as the browser draws them."""
        words = {key: value for key, value in self.sheets()["school"].items() if key.startswith("word_")}
        self.assertEqual(len(words), 17)
        # A morning and an afternoon, so that their two words are printed.
        self.change("UPDATE blocks SET period = 2, start = 800, end = 900 WHERE shift_id = 1 AND start = 610",
                    "UPDATE sessions SET start = start + 190 WHERE group_id IN (1, 3) AND start >= 610")
        for key in words:
            self.assertEqual(self.call("PUT", f"school/{key}", {"value": f"<{key}>"})[0], 200)
        group, teachers, general = self.drawn()
        for key in words.keys() - {"word_free_day", "word_others"}:
            self.assertIn(f"&lt;{key}&gt;", group, key)
        for key in words.keys() - {"word_level"}:
            self.assertIn(f"{key}&gt;", teachers, key)  # "of the teacher" changes the start of the word
        self.assertIn("&lt;word_year&gt;", general)
        self.assertEqual(self.call("POST", "settings/reset?sure=1", {"page": "school"})[0], 200)
        for page in self.drawn():
            self.assertNotIn("word_", page)
        group = self.drawn()[0]
        for key in words.keys() - {"word_free_day", "word_others"}:
            self.assertIn(words[key], group, key)

    def drawn(self):
        """All sheets of the groups, of the teachers, and the general sheet."""
        with tempfile.TemporaryDirectory() as folder:
            pages = [subprocess.run(
                [pdf.find_browser(), "--headless", f"--user-data-dir={folder}", "--disable-gpu", "--no-first-run",
                 "--dump-dom", f"http://127.0.0.1:{self.server.server_port}/sheets.html#{sheets}"],
                capture_output=True, encoding="utf-8", timeout=60).stdout
                for sheets in ("groups-0-all", "teachers-0-all", "office-0-one")]
        # Only the sheets: the page around them has its own words.
        return [page.split('<div id="paper">')[1].split("<script")[0] for page in pages]

    def test_day_with_other_times(self):
        # The second half of the day becomes a period of the afternoon.
        self.change("UPDATE blocks SET period = 2, start = 800, end = 900 WHERE shift_id = 1 AND day_id = 2 AND start = 610",
                    "UPDATE sessions SET start = start + 190 WHERE group_id IN (1, 3) AND day_id = 2 AND start >= 610")
        sheet = self.group()
        self.assertEqual([day["band"] for day in sheet["days"]], [None, "من 8:20 إلى 10:00 ومن 13:20 إلى 15:00", None])
        self.assertEqual(self.pieces(2)[2], ("gap", 200, None))
        self.assertEqual((sheet["width"], sheet["gaps"]), (210, 1))

    def test_time_without_a_session(self):
        self.change("DELETE FROM sessions WHERE group_id = 1 AND day_id = 1 AND start IN (500, 610)")
        self.assertEqual([p[:2] for p in self.pieces(1)],
                         [("empty", 50), ("session", 50), ("break", 10), ("empty", 50), ("session", 50)])
        self.assertEqual(self.sheets()["problem"], OLD)

    def test_a_session_outside_the_times_is_still_shown(self):
        self.change("UPDATE sessions SET start = 1000 WHERE group_id = 1 AND day_id = 1 AND start = 500")
        self.assertEqual(self.pieces(1)[-2:], [("gap", 290, None), ("session", 50, "Greek")])

    def test_shared_teacher(self):
        music = items(self.sheets(), "teachers")["Teacher 30"]
        self.assertEqual((music["kind"], music["hours"], music["axis"]), ("Kind 3", "2 سا و30 د", [480, 1020]))
        self.assertEqual([(day["name"], day["free"], [(c["time"], *c["texts"]) for c in day["cells"]]) for day in music["days"]],
                         [("Uno", False, [("8:20 - 9:10", "Blue A", "Room 2")]), ("Due", True, []),
                          ("Tre", False, [("11:00 - 11:50", "Red A", "Room 1"), ("16:00 - 16:50", "Red B", "Room 1")])])

    def test_empty_time(self):
        def empty(teacher):
            return items(self.sheets(), "teachers")[teacher]["empty"]
        self.assertIsNone(empty("Teacher 30"))
        self.change("UPDATE kinds SET no_holes = 'preferred' WHERE id > 1")
        self.assertEqual(empty("Teacher 30"), "4 سا و10 د")  # Red A until 11:50, Red B from 16:00
        self.assertNotIn("empty", items(self.sheets(), "teachers")["Teacher 1"])

    def test_free_day(self):
        def free():
            return [day["free"] for day in items(self.sheets(), "teachers")["Teacher 50"]["days"]]
        self.change("DELETE FROM sessions WHERE line_id = 25")
        self.assertEqual(free(), [True, False, True])
        self.change("UPDATE teachers SET free_day_id = 3 WHERE id = 50")
        self.assertEqual(free(), [False, False, True])
        self.change("UPDATE teachers SET free_day_id = 2 WHERE id = 50")  # chosen after the timetable was made
        self.assertEqual(free(), [False, False, False])
        self.change("UPDATE kinds SET free_day = 'off' WHERE id = 5")
        self.assertEqual(free(), [False, False, False])

    def test_broken_free_day_leads_to_the_teacher(self):
        self.change("UPDATE teachers SET free_day_id = 2 WHERE id = 50")
        answer = self.sheets()
        self.assertEqual([(b["session"], b["teacher"]) for b in answer["broken"]], [(None, 50)])
        self.assertFalse(answer["undo"])

    def test_homeroom_teacher(self):
        sheet = items(self.sheets(), "teachers")["Teacher 1"]
        self.assertEqual({p["name"] for p in shown(sheet) if p["other"]}, {"Greek", "Latin", "Music"})
        self.assertEqual({p["name"] for p in shown(sheet) if not p["other"]}, {"Calc", "Read"})
        self.assertEqual((sheet["own"], sheet["total"]["hours"]), ("6 سا و40 د", "10 سا"))
        self.change("DELETE FROM links WHERE group_id = 3 AND kind_id = 1",
                    "INSERT INTO links (group_id, kind_id, teacher_id) VALUES (3, 1, 1)")
        self.assertEqual([name for name in items(self.sheets(), "teachers") if name.startswith("Teacher 1")],
                         ["Teacher 1 (Red A)", "Teacher 1 (Blue A)"])

    def test_room(self):
        room = items(self.sheets(), "rooms")["Room 1"]
        self.assertEqual([(c["time"], *c["texts"]) for c in room["days"][0]["cells"]],
                         [("8:20 - 11:50", "Red A", "Early"), ("13:20 - 16:50", "Red B", "Late")])
        self.change("UPDATE groups SET room_id = 1")
        self.assertEqual(items(self.sheets(), "rooms")["Room 2"]["kind"], sheets.NO_GROUP)

    def test_level_without_timetable_has_no_sheet_but_uses_its_room(self):
        self.change("DELETE FROM sessions WHERE group_id = 3", "UPDATE levels SET has_timetable = 0 WHERE id = 2")
        answer = self.sheets()
        self.assertEqual([head["name"] for head in answer["lists"]["groups"]], ["Red"])
        self.assertNotIn("Teacher 3", items(answer, "teachers"))
        self.assertEqual(items(answer, "rooms")["Room 2"]["days"][0]["cells"][0]["texts"], ["Blue A", "Early"])

    def test_general(self):
        general = self.sheets()["lists"]["office"][0]["items"][0]["sheet"]
        self.assertEqual((general["name"], general["days"]), (sheets.GENERAL, ["Uno", "Due", "Tre"]))
        found = {(g["title"], day, s["time"], s["name"], s["teacher"])
                 for g in general["groups"] for day, some in zip(general["days"], g["days"]) for s in some}
        self.assertLessEqual({("Blue A", "Uno", "8:20 - 9:10", "Music", "Teacher 30"),
                              ("Red A", "Tre", "11:00 - 11:50", "Music", "Teacher 30")}, found)
        self.assertFalse({name for *_, name, _ in found} & {"Calc", "Read"})  # of the homeroom teachers
        shared = [c for sheet in items(self.sheets(), "teachers").values() if "axis" in sheet
                  for day in sheet["days"] for c in day["cells"]]
        self.assertEqual(len(found), len(shared))

    def test_list_of_teachers(self):
        self.change("DELETE FROM links WHERE teacher_id = 1")
        rows = {t["name"]: t for t in self.sheets()["lists"]["office"][0]["items"][1]["sheet"]["teachers"]}
        self.assertEqual(len(rows), self.one("SELECT count(*) FROM teachers"))
        self.assertEqual(rows["Teacher 1"]["groups"], sheets.NO_GROUP)
        self.assertEqual((rows["Teacher 30"]["groups"], rows["Teacher 30"]["hours"]), ("Red A B، Blue A", "2 سا و30 د"))
        with mock.patch.object(sheets, "ON_A_PAGE", len(rows) - 1):
            pages = self.sheets()["lists"]["office"][0]["items"][1:]
        self.assertEqual([len(page["sheet"]["teachers"]) for page in pages], [len(rows) - 1, 1])

    def test_nothing_yet(self):
        self.change("DELETE FROM sessions")
        answer = self.sheets()
        self.assertEqual((answer["problem"], answer["made"]), (sheets.NONE, False))
        self.change("DELETE FROM groups", "DELETE FROM blocks")
        self.assertFalse(self.sheets()["made"])


class RealSchool(Case):
    def test_totals(self):
        """Every sheet of the starting values shows as many hours as the levels and the links say."""
        class Enough(Exception):
            pass

        def first(phase, best, sessions=None, empty=None):
            if sessions:
                raise Enough(sessions)

        assign.assign(self.db, save=True)
        data = solve.read(self.db)
        with self.assertRaises(Enough) as made:
            solve.Run(data, threads=2, report=first).timetable()
        solve.save(self.db, data, made.exception.args[0])

        answer = sheets.answer()
        self.assertIsNone(answer["problem"])
        self.assertEqual([head["name"] for head in answer["lists"]["groups"]], YEARS)
        groups = [(head["name"], item["sheet"]) for head in answer["lists"]["groups"] for item in head["items"]]
        self.assertEqual(len(groups), 20)
        homeroom = [sheet for sheet in items(answer, "teachers").values() if "total" in sheet]
        self.assertEqual(len(homeroom), 20)
        for level, sheet in groups + [(sheet["level"], sheet) for sheet in homeroom]:
            with self.subTest(sheet["title"]):
                count, minutes = self.db.execute("""SELECT sum(count), sum(count * minutes) FROM lines n
                    JOIN levels l ON l.id = n.level_id WHERE l.name = ?""", [level]).fetchone()
                self.assertEqual((len(shown(sheet)), sum(p["minutes"] for p in shown(sheet))), (count, minutes))
                self.assertEqual(sheet["total"], {"count": count, "minutes": minutes, "hours": api.hours(minutes)})
                self.assertEqual((sum(r["count"] for r in sheet["table"]), sum(r["minutes"] for r in sheet["table"])),
                                 (count, minutes))
        shared = {name: sheet for name, sheet in items(answer, "teachers").items() if "total" not in sheet}
        self.assertEqual(len(shared), 7)
        for row in api.LISTS["teachers"](self.db)["rows"]:
            if row["name"] in shared:
                sheet = shared[row["name"]]
                minutes = sum(c["minutes"] for day in sheet["days"] for c in day["cells"])
                self.assertEqual((sheet["hours"], row["hours"]), (api.hours(minutes), api.hours(minutes)), row["name"])
                self.assertTrue(any(day["free"] for day in sheet["days"]), row["name"])
