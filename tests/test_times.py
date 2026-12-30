from ecole import api, reasons, times
from ecole.check import check
from tests.test_check import Tiny
from tests.test_db import Case
from tests.test_server import Web

EMPTY = {"morning": None, "break": None, "afternoon": None}
STAYS = " التوقيت الحالي يبقى كما هو حتى تنشئ توقيتا جديدا."


class Times(Web):
    def page(self):
        status, data = self.call("GET", "times")
        self.assertEqual(status, 200)
        return data

    def blocks(self, where="1"):
        """With the ids: a day that is saved without a change is not written again."""
        return [tuple(row) for row in self.db.execute(f"SELECT * FROM blocks WHERE {where} ORDER BY id")]

    def day(self, level, shift, day):
        return [tuple(row) for row in self.db.execute(
            "SELECT period, start, end FROM blocks WHERE level_id = ? AND shift_id = ? AND day_id = ? ORDER BY start",
            (level, shift, day))]

    def save(self, level, shift, day, morning=None, pause=None, afternoon=None, sure=False):
        return self.call("POST", "times/day" + "?sure=1" * sure, self.body(level, shift, day, morning, pause, afternoon))

    @staticmethod
    def body(level, shift, day, morning=None, pause=None, afternoon=None):
        return {"level_id": level, "shift_id": shift, "day_id": day, "morning": morning, "break": pause, "afternoon": afternoon}

    @staticmethod
    def copy(level, shift, day, days, levels, first=True, second=True):
        return {"level_id": level, "shift_id": shift, "day_id": day, "days": days, "levels": levels,
                "first": first, "second": second}


class SeedTimes(Times, Case):
    """The starting values: level 1 is a year with a short Thursday, level 4 one with a long Thursday."""

    def test_every_day_survives_a_save_without_a_change(self):
        rows = self.page()["rows"]
        self.assertEqual(len(rows), 6 * 3 * 5)
        before = self.blocks()
        for row in rows:
            self.assertIsNone(row["other"])
            body = {key: row[key] for key in ("level_id", "shift_id", "day_id", *EMPTY)}
            self.assertEqual(self.call("POST", "times/day", body)[0], 200)
        self.assertEqual(self.blocks(), before)

    def test_tuesday_and_both_thursdays(self):
        rows = {(r["level_id"], r["shift_id"], r["day_id"]): [r["morning"], r["break"], r["afternoon"], r["hours"]]
                for r in self.page()["rows"]}
        self.assertEqual(rows[1, 1, 3], [[480, 675], [570, 585], None, "3 سا"])
        self.assertEqual(rows[1, 2, 3], [[480, 750], None, None, "4 سا و30 د"])
        self.assertEqual(rows[1, 3, 3], [[750, 1020], None, None, "4 سا و30 د"])
        self.assertEqual(rows[1, 3, 5], [[660, 840], None, None, "3 سا"])
        self.assertEqual(rows[4, 1, 5], [[480, 675], [570, 585], [780, 870], "4 سا و30 د"])
        self.assertEqual(rows[4, 3, 5], [[630, 780], None, [900, 1020], "4 سا و30 د"])

    def test_ramadan(self):
        """The double shift 30 minutes later, the break of the single shift 5 minutes shorter."""
        old = {key: self.day(*key) for key in ((1, 2, 1), (4, 3, 5), (1, 3, 3))}
        everyone = [6, 1, 2, 3, 4, 5]
        self.assertEqual(self.call("POST", "times/move", {"minutes": 30, "shifts": [2, 3], "levels": everyone})[0], 200)
        for key, blocks in old.items():
            self.assertEqual(self.day(*key), [(p, start + 30, end + 30) for p, start, end in blocks])
        self.assertEqual(self.save(1, 1, 1, [480, 670], [570, 580], [780, 900])[0], 200)
        status, page = self.call("POST", "times/copy", self.copy(1, 1, 1, [1, 2, 3, 4, 5], everyone, second=False))
        self.assertEqual(status, 200)
        for level in everyone:
            for day in (1, 2, 3, 4, 5):
                self.assertEqual(self.day(level, 1, day)[:2], [(1, 480, 570), (1, 580, 670)])
        self.assertEqual([len(self.day(level, 1, day)) for level, day in ((1, 3), (1, 5), (4, 5), (1, 4))], [2, 2, 3, 3])
        self.assertTrue(all(level["fits"] for level in page["levels"] if level["has_timetable"]))

    def test_day_off_names_the_day_and_the_levels(self):
        self.asks("إيقاف الدراسة يوم الخميس؟ تبقى أوقاته محفوظة، وترجع إذا أرجعته يوم دراسة.", "PUT", "days/5", {"active": 0})
        before = self.blocks()
        found = [r for r in reasons.find(self.db) if r.page in ("days", "times")
                 or r.page == "hours" and "مجموع الحصص" in r.sentence]
        self.assertEqual([r.sentence for r in found], [
            "الخميس ليس يوم دراسة الآن، فالوقت لا يكفي لحصص: السنة الأولى، السنة الثانية، السنة الثالثة، السنة الرابعة، وغيرها. "
            "الحل: أرجعه يوم دراسة، أو أضف وقتا في الأيام الأخرى، أو أنقص الحصص."])
        data = self.call("GET", "times/days")[1]
        self.assertEqual((data["messages"], data["days"][-1]["active"]), ([found[0].sentence], 0))
        self.assertNotIn(5, {row["day_id"] for row in self.page()["rows"]})
        checks = self.call("GET", "generate")[1]["checks"]
        self.assertIn((found[0].sentence, "days.html"), [(c["sentence"], c["page"]) for c in checks])
        self.assertEqual(self.call("PUT", "days/5", {"active": 1})[0], 200)  # nothing to ask, nothing is lost
        self.assertEqual(self.blocks(), before)
        self.assertEqual(self.call("GET", "times/days")[1]["messages"], [])


class TinyTimes(Tiny, Times):
    """Red (level 1) has the groups 1 and 2, Blue (level 2) has the group 3. Festa (day 4) is no study day."""

    def test_break_in_the_afternoon_and_back(self):
        for parts, blocks in (
            (([500, 710], [600, 610], None), [(1, 500, 600), (1, 610, 710)]),
            (([500, 600], None, [700, 900]), [(1, 500, 600), (2, 700, 900)]),
            (([500, 600], [800, 810], [700, 900]), [(1, 500, 600), (2, 700, 800), (2, 810, 900)]),
            (([500, 700], [600, 610], [700, 900]), [(1, 500, 600), (1, 610, 700), (2, 700, 900)]),
            ((None, None, [700, 900]), [(1, 700, 900)]),
            (([0, 1440], None, None), [(1, 0, 1440)]),
            ((None, None, None), []),
        ):
            with self.subTest(parts=parts):
                status, page = self.save(1, 1, 2, *parts)
                self.assertEqual((status, self.day(1, 1, 2)), (200, blocks))
                row = [r for r in page["rows"] if (r["level_id"], r["shift_id"], r["day_id"]) == (1, 1, 2)]
                self.assertEqual([[r["morning"], r["break"], r["afternoon"]] for r in row],
                                 [[parts[0] or parts[2], parts[1], parts[0] and parts[2]]] * bool(blocks))

    def test_wrong_times(self):
        before = self.blocks()
        for parts, sentence in (
            (([500, None],), times.NOT_CHOSEN),
            (([501, 600],), times.NOT_A_STEP),
            (([600, 600],), "Uno: نهاية الفترة الصباحية يجب أن تكون بعد بدايتها. غيّر أحد الوقتين."),
            (([500, 700], None, [690, 800]), times.CROSSED),
            (([500, 700], [500, 510]), times.BREAK_OUTSIDE),
            (([500, 700], [690, 810], [800, 900]), times.BREAK_OUTSIDE),
            ((None, [500, 510]), times.BREAK_OUTSIDE),
        ):
            with self.subTest(parts=parts):
                status, data = self.save(1, 1, 1, *parts)
                self.assertEqual((status, data), (409, {"error": sentence.format(day="Uno")}))
        good = self.body(1, 1, 1, [500, 600])
        for body in ([], {}, {**good, "level_id": "1"}, {**good, "morning": [500]}, {**good, "morning": [500, 1445]},
                     {**good, "morning": ["8:00", 600]}, {**good, "morning": [True, 600]}, {**good, "more": 1}):
            self.refuses(400, api.INCOMPLETE, "POST", "times/day", body)
        self.refuses(409, api.STALE, "POST", "times/day", {**good, "shift_id": 9})
        for method, path in (("POST", "times"), ("GET", "times/day"), ("POST", "times/x"), ("DELETE", "times/day")):
            self.refuses(404, api.UNKNOWN, method, path, {} if method == "POST" else None)
        self.assertEqual(self.blocks(), before)

    def test_forms_that_a_row_cannot_show(self):
        key = "level_id = 1 AND shift_id = 1 AND day_id = 1"
        for some, text in (
            (((1, 480, 540), (2, 600, 660), (3, 700, 760)), "من 8:00 إلى 9:00، من 10:00 إلى 11:00، من 11:40 إلى 12:40"),
            (((1, 480, 540), (1, 550, 600), (1, 610, 660)), "من 8:00 إلى 9:00 ومن 9:10 إلى 10:00 ومن 10:10 إلى 11:00"),
            (((1, 480, 540), (1, 550, 600), (2, 700, 760), (2, 770, 800)),
             "من 8:00 إلى 9:00 ومن 9:10 إلى 10:00، من 11:40 إلى 12:40 ومن 12:50 إلى 13:20"),
            (((1, 480, 540), (1, 540, 600)), "من 8:00 إلى 9:00 ومن 9:00 إلى 10:00"),  # side by side
            (((2, 480, 540),), "من 8:00 إلى 9:00"),
        ):
            with self.subTest(text=text):
                self.change(f"DELETE FROM blocks WHERE {key}")
                for period, start, end in some:
                    self.change(f"""INSERT INTO blocks (level_id, shift_id, day_id, period, start, end)
                                    VALUES (1, 1, 1, {period}, {start}, {end})""")
                before = self.blocks(key)
                row = next(r for r in self.page()["rows"] if (r["level_id"], r["shift_id"], r["day_id"]) == (1, 1, 1))
                self.assertEqual((row["other"], {part: row[part] for part in EMPTY}), (text, EMPTY))
                # Other changes leave it, or move it whole.
                self.save(1, 1, 2, [500, 600])
                self.assertEqual(self.blocks(key), before)
                for minutes in (30, -30):
                    self.call("POST", "times/move", {"minutes": minutes, "shifts": [1], "levels": [1]})
                self.assertEqual(self.blocks(key), before)
                question = f"أوقات يوم Uno (Red) لا تظهر كاملة في هذا الجدول: {text}. هل تريد حذفها وكتابة أوقات أخرى مكانها؟"
                self.assertEqual(self.save(1, 1, 1, [500, 600]), (409, {"question": question}))
                body = self.copy(1, 1, 2, [1], [1])
                self.assertEqual(self.call("POST", "times/copy", body), (409, {"question": question}))
                self.assertEqual(self.blocks(key), before)
            # It can be copied as it is, but the first period always gets the number 1.
            self.call("POST", "times/copy?sure=1", self.copy(1, 1, 1, [2], [2]))
            first = some[0][0] - 1
            self.assertEqual(self.day(2, 1, 2), [(period - first, start, end) for period, start, end in some])

    def test_copy(self):
        self.save(1, 1, 1, [500, 700], [600, 610], [800, 900])
        self.save(1, 1, 3, [450, 550], None, [700, 750])
        source = self.day(1, 1, 1)
        others = self.blocks("shift_id = 2")
        self.assertEqual(self.call("POST", "times/copy", self.copy(1, 1, 1, [1, 2], [1, 2]))[0], 200)
        for key in ((1, 1, 1), (1, 1, 2), (2, 1, 1), (2, 1, 2)):
            self.assertEqual(self.day(*key), source)
        self.assertEqual(len(self.day(2, 1, 3)), 2)
        self.call("POST", "times/copy", self.copy(1, 1, 1, [3], [1], second=False))
        self.assertEqual(self.day(1, 1, 3), [(1, 500, 600), (1, 610, 700), (2, 700, 750)])
        self.assertEqual(self.blocks("shift_id = 2"), others)

    def test_copy_one_part(self):
        self.save(1, 1, 1, [500, 700], [600, 610], [800, 900])
        self.save(1, 1, 2, [450, 550], None, [820, 850])
        self.save(1, 1, 3, [450, 850])
        self.call("POST", "times/copy", self.copy(1, 1, 1, [2], [1], second=False))
        self.assertEqual(self.day(1, 1, 2), [(1, 500, 600), (1, 610, 700), (2, 820, 850)])
        self.save(1, 1, 2, [450, 550], None, [820, 850])
        self.call("POST", "times/copy", self.copy(1, 1, 1, [2], [1], first=False))
        self.assertEqual(self.day(1, 1, 2), [(1, 450, 550), (2, 800, 900)])
        self.call("POST", "times/copy", self.copy(1, 1, 3, [2], [1], first=False))  # it has no second period
        self.assertEqual(self.day(1, 1, 2), [(1, 450, 550)])
        before = self.blocks()
        self.refuses(409, times.COPY_CROSSED.format(day="Tre", level="Red"), "POST", "times/copy",
                     self.copy(1, 1, 1, [2, 3], [1], first=False))
        self.assertEqual(self.blocks(), before)  # not one of the two days
        self.save(1, 1, 2)
        self.call("POST", "times/copy", self.copy(1, 1, 1, [2], [1], first=False))
        self.assertEqual(self.day(1, 1, 2), [(1, 800, 900)])

    def test_wrong_copy(self):
        for body, sentence in ((self.copy(1, 1, 1, [1], [1]), times.NOTHING_ELSE),
                               (self.copy(1, 1, 1, [], [1]), times.NOT_CHOSEN_COPY),
                               (self.copy(1, 1, 1, [2], []), times.NOT_CHOSEN_COPY),
                               (self.copy(1, 1, 1, [2], [1], False, False), times.NOTHING_TO_COPY),
                               (self.copy(1, 1, 1, [2, 99], [1]), api.STALE)):
            self.refuses(409, sentence, "POST", "times/copy", body)
        for body in ([], {}, self.copy(1, 1, 1, 2, [1]), self.copy("1", 1, 1, [2], [1]), self.copy(1, 1, 1, ["2"], [1])):
            self.refuses(400, api.INCOMPLETE, "POST", "times/copy", body)

    def test_move(self):
        self.change("INSERT INTO blocks (level_id, shift_id, day_id, period, start, end) VALUES (1, 1, 4, 1, 500, 600)")
        before, others = self.blocks("level_id = 1 AND shift_id = 1"), self.blocks("level_id = 2 OR shift_id = 2")
        for minutes in (30, 100, -200):
            self.assertEqual(self.call("POST", "times/move", {"minutes": minutes, "shifts": [1], "levels": [1]})[0], 200)
        self.assertEqual(self.blocks("level_id = 1 AND shift_id = 1"),
                         [(*b[:5], b[5] - 70, b[6] - 70) for b in before])  # also the day that is switched off
        self.assertEqual(self.blocks("level_id = 2 OR shift_id = 2"), others)
        now = self.blocks()
        for body, status, sentence in (
            ({"minutes": -435, "shifts": [1], "levels": [1]}, 409, times.OUT_OF_DAY),
            ({"minutes": 435, "shifts": [1, 2], "levels": [1]}, 409, times.OUT_OF_DAY),
            ({"minutes": 7, "shifts": [1], "levels": [1]}, 409, times.NOT_A_STEP),
            ({"minutes": 5, "shifts": [], "levels": [1]}, 409, times.NOT_CHOSEN_MOVE),
            ({"minutes": 5, "shifts": [1], "levels": [9]}, 409, api.STALE),
            ({"minutes": "5", "shifts": [1], "levels": [1]}, 400, api.INCOMPLETE),
        ):
            self.refuses(status, sentence, "POST", "times/move", body)
        self.assertEqual(self.blocks(), now)

    def test_groups_that_overlap_in_a_room(self):
        self.assertEqual(self.page()["messages"], [])
        status, page = self.save(1, 1, 2, [500, 820], [600, 610])
        self.assertEqual(status, 200)
        self.assertEqual(page["messages"], ["Room 1: فيها Red A وRed B معا يوم Due من 13:20 إلى 13:40. الحل: غيّر حجرة أحد الفوجين أو دوامه."])
        self.assertIn(page["messages"][0], [r.sentence for r in reasons.find(self.db)])

    def test_a_change_keeps_the_timetable(self):
        self.by_hand()
        before = self.one("SELECT group_concat(id || ':' || day_id || ':' || start) FROM sessions")
        self.save(1, 1, 1, [500, 720], [600, 620])
        self.asks("إيقاف الدراسة يوم Tre؟ تبقى أوقاته محفوظة، وترجع إذا أرجعته يوم دراسة." + STAYS, "PUT", "days/3", {"active": 0})
        self.assertEqual(self.one("SELECT group_concat(id || ':' || day_id || ':' || start) FROM sessions"), before)
        home = self.call("GET", "home")[1]
        self.assertIn("لم يعد يوافق", next(s["sentence"] for s in home["stages"] if s["stage"] == "generate"))
        self.assertEqual(home["next"], "times")  # the reason comes first
        self.assertEqual(self.call("GET", "sheets")[0], 200)
        self.assertTrue(check(self.db))

    def test_locked_session_on_a_day_that_is_switched_off(self):
        self.by_hand()
        self.change("UPDATE sessions SET locked = 1 WHERE group_id = 1 AND day_id = 3", "UPDATE days SET active = 0 WHERE id = 3",
                    "UPDATE lines SET count = 2 WHERE id IN (11, 12)", "UPDATE lines SET count = 3 WHERE id IN (21, 22)")
        from ecole import generate
        from ecole.solve import Run, why
        data = generate.read(self.db)
        with self.assertRaises(generate.Stopped) as stopped:
            Run(data).timetable()
        self.assertEqual([r.sentence for r in why(stopped.exception, data, 1, 1, 0)],
                         [reasons.reason("locked", group="Red A", day="Tre", start="8:20").sentence])

    def test_days(self):
        self.assertEqual([d["id"] for d in self.call("GET", "times/days")[1]["days"]], [4, 1, 2, 3])
        self.assertEqual([d["id"] for d in self.call("POST", "times/order", [2, 1, 3, 4])[1]["days"]], [2, 1, 3, 4])
        self.assertEqual([d["id"] for d in self.page()["days"]], [2, 1, 3])
        self.refuses(409, api.STALE, "POST", "times/order", [1, 2])
        self.assertEqual(self.call("PUT", "days/1", {"name": "Lunes"})[1]["name"], "Lunes")
        self.refuses(409, "هذا الاسم موجود من قبل. اكتب اسما آخر.", "PUT", "days/1", {"name": "Due"})
        self.refuses(409, "لا يمكن حذف هذا اليوم لأن له أوقات دراسة. أوقف الدراسة فيه بدلا من حذفه.", "DELETE", "days/1")
        status, new = self.call("POST", "days", {"name": "Otto", "active": 1})
        self.assertEqual((status, new["pos"], new["active"]), (200, 5, 1))
        self.asks("حذف Otto؟", "DELETE", f"days/{new['id']}")

    def test_shifts(self):
        status, new = self.call("POST", "shifts", {"name": " Night "})
        self.assertEqual((status, new["name"], new["pos"]), (200, "Night", 3))
        self.assertEqual([(s["name"], s["groups"]) for s in self.call("GET", "times/shifts")[1]["shifts"]],
                         [("Early", "فوجان"), ("Late", "فوج واحد"), ("Night", "")])
        self.assertEqual(self.save(1, new["id"], 1, [600, 700])[0], 200)
        night, early = (self.page()["levels"][0]["shifts"][at] for at in (2, 0))
        self.assertEqual((night["time"], night["of_time"], early["of_time"]),
                         ("1 سا و40 د", "الوقت أقصر من الحصص: 8 سا و20 د", "مناسب"))
        self.assertEqual(self.save(1, 1, 1, [500, 715], [600, 610])[0], 200)
        self.assertEqual(self.page()["levels"][0]["shifts"][0]["of_time"], "الوقت أطول من الحصص: 5 د")
        self.asks("حذف Night؟ تحذف معه أوقاته.", "DELETE", f"shifts/{new['id']}")
        self.assertEqual(self.one("SELECT count(*) FROM blocks WHERE shift_id = ?", new["id"]), 0)
        self.refuses(409, "لا يمكن حذف هذا الدوام لأن فيه فوجين. اختر دواما آخر مكانه أولا.", "DELETE", "shifts/1")

    def test_empty_school(self):
        self.change("DELETE FROM links", "DELETE FROM groups", "DELETE FROM blocks", "DELETE FROM shifts", "UPDATE days SET active = 0")
        page = self.page()
        self.assertEqual((page["days"], page["shifts"], page["rows"], page["messages"]), ([], [], [], []))
        self.assertEqual(self.call("GET", "times/days")[1]["messages"], [])
