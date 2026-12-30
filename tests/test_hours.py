from ecole import api, db, generate, hours
from ecole.check import check
from tests.test_check import CALC, GREEK, LATIN, MUSIC, Tiny
from tests.test_server import Web

STAYS = " التوقيت الحالي يبقى كما هو حتى تنشئ توقيتا جديدا."


class Hours(Tiny, Web):
    """Red (level 1) has the groups 1 and 2, Blue (level 2) has the group 3. A week is 10 hours."""

    def page(self):
        status, data = self.call("GET", "hours")
        self.assertEqual(status, 200)
        return data

    def level(self, id):
        return next(level for level in self.page()["levels"] if level["id"] == id)

    def lines(self, level):
        return [tuple(row) for row in self.db.execute(
            f"SELECT subject_id, label, minutes, count, {api.IS_HARD} FROM lines n WHERE level_id = ? ORDER BY subject_id, id", (level,))]

    def sessions(self):
        return [tuple(row) for row in self.db.execute("SELECT * FROM sessions ORDER BY id")]

    def home(self):
        return self.call("GET", "home")[1]["sentence"]

    def outdated(self):
        return next(s["sentence"] for s in self.call("GET", "stages")[1]["stages"] if s["stage"] == "generate")

    def test_total_against_every_shift(self):
        red = self.level(1)
        self.assertEqual((red["total"], red["lines"], red["fits"], red["slow"]), ("10 سا", 5, True, None))
        self.assertEqual([(s["name"], s["time"], s["text"], s["fits"], s["used"]) for s in red["shifts"]],
                         [("Early", "10 سا", "مناسب", True, True), ("Late", "10 سا", "مناسب", True, True)])
        self.assertEqual([s["used"] for s in self.level(2)["shifts"]], [True, False])
        self.assertEqual(self.call("PUT", "lines/11", {"count": 3, "minutes": 55})[0], 200)
        self.assertEqual({s["text"] for s in self.level(1)["shifts"]}, {"ينقص 35 د"})
        self.assertFalse(self.level(1)["fits"])
        self.call("PUT", "lines/11", {"count": 6, "minutes": 50})
        self.assertEqual({s["text"] for s in self.level(1)["shifts"]}, {"يزيد 1 سا و40 د"})
        self.assertTrue(self.level(2)["fits"])
        self.change("DELETE FROM blocks WHERE level_id = 2 AND shift_id = 2")
        self.assertEqual([s["text"] for s in self.level(2)["shifts"]], ["مناسب", "بدون أوقات"])
        self.assertTrue(self.level(2)["fits"])  # no group has this shift

    def test_lengths_that_make_the_solver_slower(self):
        # The times are multiples of 10 minutes. Two levels are not enough to make a difference.
        self.change("UPDATE lines SET minutes = 45 WHERE id IN (11, 21)", "UPDATE lines SET minutes = 55 WHERE id = 12")
        self.assertEqual({level["slow"] for level in self.page()["levels"]}, {None})
        self.call("POST", "hours/level", {"name": "Green", "like": 2})
        red, blue, _ = self.page()["levels"]
        self.assertIn("حصص مدتها 45 و55 دقيقة", red["slow"])
        self.assertIn("حصص مدتها 45 دقيقة", blue["slow"])
        self.call("PUT", "levels/2", {"has_timetable": 0})
        self.assertIsNone(self.level(1)["slow"])

    def test_lines_of_a_subject_together(self):
        self.call("POST", "lines", {"level_id": 1, "subject_id": CALC, "label": "Tables", "minutes": 25, "count": 2})
        rows = [(r["subject_id"], r.get("subject"), r["hours"]) for r in self.page()["rows"] if r["level_id"] == 1]
        self.assertEqual(rows[:3], [(1, "Calc (6 حصص، 4 سا و10 د)", "3 سا و20 د"), (1, None, "50 د"), (2, "Read (4 حصص، 3 سا و20 د)", "3 سا و20 د")])

    def test_removed_line_that_has_sessions(self):
        self.by_hand()
        self.assertIn("التوقيت جاهز", self.home())
        before, others = self.sessions(), self.lines(2)
        sheets = self.call("GET", "sheets")[1]["lists"]
        self.asks("حذف حصة «Calc» من Red؟" + STAYS, "DELETE", "lines/11")
        self.assertEqual(self.sessions(), before)
        self.assertEqual(self.call("GET", "sheets")[1]["lists"], sheets)  # the old sheets can still be printed
        self.assertNotIn(CALC, [row[0] for row in self.lines(1)])
        self.assertNotIn(11, [row["id"] for row in self.page()["rows"]])
        self.assertEqual(self.level(1)["total"], "6 سا و40 د")
        self.assertEqual(self.lines(2), others)
        self.assertEqual({b.group for b in check(self.db) if b.mode == "strict"}, {"Red A", "Red B"})
        self.assertEqual(self.outdated(), "توقيت فوجين (Red A، Red B) لم يعد يوافق معلومات المدرسة. الحل: أنشئ التوقيت من جديد.")
        self.refuses(404, api.GONE, "DELETE", "lines/11?sure=1")

        # Another line in its place, and a new timetable: nothing is left of the old one.
        self.call("POST", "lines", {"level_id": 1, "subject_id": CALC, "minutes": 50, "count": 4})
        self.assertIn("توقيت فوجين", self.outdated())
        from ecole.solve import Run
        data = generate.read(self.db)
        generate.save(self.db, data, Run(data).timetable()[0])
        self.assertEqual(self.one("SELECT count(*) FROM lines WHERE level_id IS NULL"), 0)
        self.assertEqual([b for b in check(self.db) if b.mode == "strict"], [])
        self.assertIn("التوقيت جاهز", self.home())

    def test_removed_line_with_a_locked_session_stops_the_solver(self):
        self.by_hand()
        self.change("UPDATE sessions SET locked = 1 WHERE line_id = 11 AND group_id = 1")
        self.call("DELETE", "lines/11?sure=1")
        from ecole.solve import Run
        with self.assertRaises(generate.Stopped) as stopped:
            Run(generate.read(self.db))
        self.assertEqual(stopped.exception.reason, "locked")

    def test_removed_line_without_sessions(self):
        self.asks("حذف حصة «Music» من Blue؟", "DELETE", "lines/23")
        self.assertEqual(self.one("SELECT count(*) FROM lines WHERE id = 23"), 0)
        self.refuses(404, api.GONE, "DELETE", "lines/23")

    def test_the_home_page_names_the_levels_of_many_groups(self):
        self.by_hand()
        self.change("INSERT INTO rooms (id, name) VALUES (3, 'Room 3')")
        for name in "CDE":
            self.change(f"INSERT INTO groups (level_id, name, shift_id, room_id) VALUES (1, '{name}', 1, 3)")
            self.change("""INSERT INTO links (group_id, kind_id, teacher_id)
                           SELECT (SELECT max(id) FROM groups), kind_id, teacher_id FROM links WHERE group_id = 1""")
            self.change("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) SELECT max(id), 11, 1, 500, 50 FROM groups")
        self.assertIn("توقيت 3 أفواج (Red C، Red D، Red E) لم يعد", self.outdated())
        self.change("UPDATE lines SET count = 5 WHERE id = 11")
        self.assertIn("توقيت 5 أفواج (Red) لم يعد", self.outdated())
        self.change("UPDATE lines SET count = 4 WHERE id = 21")
        self.assertIn("توقيت 6 أفواج (Red، Blue) لم يعد", self.outdated())

    def arrange(self, *boxes, mode="strict", level=1, subject=CALC, sure=False):
        body = {"level": level, "subject": subject, "mode": mode,
                "boxes": [{"arrow": arrow, "lines": lines} for arrow, lines in boxes]}
        return self.call("POST", "hours/boxes" + "?sure=1" * sure, body)

    def test_an_order_is_saved_as_a_whole(self):
        status, data = self.arrange(("day", [11, 11]), ("next", [11]))
        self.assertEqual(status, 200)
        order, = data["orders"]
        self.assertEqual(order["boxes"], [{"arrow": "day", "lines": [11, 11]}, {"arrow": "any", "lines": [11]}])
        self.assertEqual((order["mode"], order["now"], order["problems"]), ("strict", hours.NO_TIMETABLE, []))
        self.assertEqual(self.orders(), [(1, CALC, "strict", [{11: 2}, {11: 1}], ["day"])])
        self.assertEqual(self.page()["orders"], data["orders"])
        self.arrange(("any", [11]), mode="off")
        self.assertEqual((self.orders()[0][2:], self.page()["orders"][0]["now"]), (("off", [{11: 1}], []), hours.NOW_OFF))

    def test_the_order_against_the_timetable(self):
        self.by_hand()  # Calc: on each day, at most 2
        self.assertEqual(self.arrange(("any", [11, 11, 11, 11]))[1]["orders"][0]["now"], hours.NOW_KEPT)
        order, = self.arrange(("next", [11, 11, 11]), ("any", [11]))[1]["orders"]
        self.assertEqual((order["isKept"], order["now"].startswith("التوقيت الحالي يخالفه في ")), (False, True))

    def test_an_order_that_counting_proves_impossible(self):
        order, = self.arrange(("day", [11]), ("day", [11]), ("any", [11]))[1]["orders"]  # 2 on a day at most
        self.assertIn("(الخانات من 1 إلى 3)", order["problems"][0])
        self.assertEqual(self.arrange(("day", [11]), ("day", [11]), ("any", [11]), mode="preferred")[1]["orders"][0]["problems"], [])

    def test_an_order_is_removed_after_a_question(self):
        self.arrange(("any", [11]))
        data = self.asks("حذف ترتيب «Calc» في Red؟ تبقى الحصص، ويصبح البرنامج حرا في ترتيبها.", "POST", "hours/boxes",
                         {"level": 1, "subject": CALC, "mode": "strict", "boxes": []})
        self.assertEqual(data["orders"], [])
        self.assertEqual(self.orders(), [])

    def test_wrong_boxes(self):
        self.arrange(("any", [11]))
        for boxes, level in ((("any", [11] * 5),), 1), ((("any", [12]),), 1), ((("any", [21]),), 1), ((("any", [11]),), 99):
            self.assertEqual(self.arrange(*boxes, level=level)[0], 409)
        for boxes in (("soon", [11]),), (("any", []),), (("any", ["11"]),):
            self.assertEqual(self.arrange(*boxes)[0], 400)
        self.assertEqual(self.arrange(("any", [11]), mode="often")[0], 400)
        self.assertEqual(self.orders(), [(1, CALC, "strict", [{11: 1}], [])])

    def test_copy_lines(self):
        self.by_hand()
        before = self.sessions()
        self.change("UPDATE lines SET label = 'Songs' WHERE id = 23")
        self.hard("strict", 23)
        self.asks("نسخ الحصص والترتيب والقواعد من Blue إلى Red؟ تحذف الحصص الموجودة الآن في Red مع ترتيبها." + STAYS, "POST", "hours/copy", {"source": 2, "target": 1})
        self.assertEqual(self.lines(1), self.lines(2))
        self.assertIn((MUSIC, "Songs", 50, 1, 1), self.lines(1))
        self.assertEqual(self.sessions(), before)
        for body in ({"source": 1, "target": 99}, {"source": 99, "target": 1}, {"source": 1}):
            self.refuses(409, api.STALE, "POST", "hours/copy?sure=1", body)
        self.refuses(400, api.INCOMPLETE, "POST", "hours/copy?sure=1", {"source": 1, "target": 1})
        self.refuses(400, api.INCOMPLETE, "POST", "hours/copy?sure=1", [1, 2])

    def test_copied_lines_bring_the_order(self):
        self.change("INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES (31, 1, 1, 'Tables', 50, 2)")
        self.order("strict", ["next", "day"], {11: 1}, {31: 2}, {11: 2})
        self.order("preferred", [], {21: 5}, level=2)
        self.assertEqual(self.call("POST", "hours/copy?sure=1", {"source": 1, "target": 2})[0], 200)
        self.assertEqual(self.call("POST", "hours/level", {"name": "Green", "like": 1})[0], 200)
        found = self.orders()
        self.assertEqual([order[0] for order in found], [1, 2, 3])
        for level, subject, mode, boxes, arrows in found:
            names = {row["id"]: row["label"] for row in self.db.execute("SELECT * FROM lines WHERE level_id = ? AND subject_id = 1", (level,))}
            self.assertEqual((subject, mode, arrows), (CALC, "strict", ["next", "day"]))
            self.assertEqual([{names[line]: n for line, n in box.items()} for box in boxes], [{"": 1}, {"Tables": 2}, {"": 2}])

    def test_the_order_when_a_line_changes_on_the_page(self):
        self.by_hand()
        self.change("INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES (31, 1, 1, 'Tables', 50, 1)")
        self.order("strict", ["day", "next"], {11: 2}, {31: 1}, {11: 1})
        self.assertEqual(self.call("PUT", "lines/11", {"label": "New", "minutes": 40, "count": 6, "subject_id": CALC})[0], 200)
        self.assertEqual(self.orders()[0][3:], ([{11: 2}, {31: 1}, {11: 1}], ["day", "next"]))
        self.assertEqual(self.call("PUT", "lines/11", {"count": 2})[0], 200)
        self.assertEqual(self.orders()[0][3:], ([{11: 2}, {31: 1}], ["day"]))
        self.assertEqual(self.call("DELETE", "lines/11?sure=1")[0], 200)  # the timetable keeps its sessions
        self.assertEqual(self.orders()[0][3:], ([{31: 1}], []))

    def test_new_level_like_another(self):
        status, data = self.call("POST", "hours/level", {"name": " Green ", "like": 1})
        self.assertEqual(status, 200)
        green = self.level(data["added"])
        self.assertEqual((green["name"], green["fits"], green["has_timetable"]), ("Green", True, 1))
        self.assertEqual(self.lines(green["id"]), self.lines(1))
        times = "SELECT group_concat(shift_id || day_id || period || start || end) FROM blocks WHERE level_id = ?"
        self.assertEqual(self.one(times, green["id"]), self.one(times, 1))
        self.assertEqual([level["name"] for level in self.page()["levels"]], ["Red", "Blue", "Green"])
        before = list(self.db.iterdump())
        self.refuses(409, "هذا الاسم موجود من قبل. اكتب اسما آخر.", "POST", "hours/level", {"name": "Green", "like": 1})
        self.refuses(409, "الاسم فارغ. اكتب الاسم ثم احفظ من جديد.", "POST", "hours/level", {"name": " ", "like": 1})
        self.refuses(409, api.STALE, "POST", "hours/level", {"name": "Grey", "like": 99})
        self.assertEqual(list(self.db.iterdump()), before)
        self.asks("حذف Green؟ تحذف معه حصصه وأوقاته.", "DELETE", f"levels/{green['id']}")
        self.refuses(409, "لا يمكن حذف هذا المستوى لأن فيه فوجين. احذف الأفواج أولا.", "DELETE", "levels/1")

    def test_first_level(self):
        self.change("DELETE FROM groups", "DELETE FROM levels")
        data = self.call("POST", "hours/level", {"name": "Green", "like": None})[1]
        self.assertEqual([(v["name"], v["has_timetable"], v["total"]) for v in data["levels"]], [("Green", 1, "0 سا")])

    def test_order(self):
        self.assertEqual([v["id"] for v in self.call("POST", "hours/order", [2, 1])[1]["levels"]], [2, 1])
        for body in ([2], [2, 1, 1], [2, 1, 3], {"ids": [2, 1]}, [2, "1"]):
            self.refuses(409, api.STALE, "POST", "hours/order", body)

    def test_level_without_a_timetable_needs_no_shared_teacher(self):
        self.by_hand()
        self.change("DELETE FROM links WHERE kind_id <> 1 AND group_id = 3")
        self.assertIn("ينقصه أستاذ (Blue A)", self.home())
        self.assertEqual(self.call("PUT", "levels/2", {"has_timetable": 0})[0], 200)
        row = next(row for row in self.call("GET", "distribution")[1]["rows"] if row["id"] == 3)
        self.assertEqual(list(row["teachers"]), ["1"])
        self.assertEqual(self.call("GET", "distribution/proposal")[1]["changes"], [])
        self.assertIn("توقيت فوج واحد (Blue A) لم يعد", self.outdated())
        self.assertEqual(len(self.lines(2)), 4)  # they are back with the switch

    def test_wrong_values(self):
        for value in (7, 52, 1):
            self.refuses(409, api.NOT_A_STEP, "PUT", "lines/11", {"minutes": value})
        for row in ({"minutes": 0}, {"minutes": -5}, {"minutes": None}, {"minutes": "x"}, {"count": 0}, {"count": None}, {"count": 1.5}):
            with self.subTest(row=row):
                self.refuses(409, "العدد يجب أن يكون أكبر من 0. اكتب عددا آخر.", "PUT", "lines/11", row)
        self.refuses(409, "العدد يجب أن يكون أكبر من 0. اكتب عددا آخر.", "PUT", "subjects/1", {"max_per_day": ""})
        for method, path in (("GET", "hours/copy"), ("POST", "hours"), ("POST", "hours/x"), ("DELETE", "hours/copy")):
            self.refuses(404, api.UNKNOWN, method, path, {} if method == "POST" else None)

    def test_subjects(self):
        new = {"name": "Chess", "short": "", "color": "#ffffff", "kind_id": 1, "max_per_day": 1}
        status, chess = self.call("POST", "subjects", new)
        self.assertEqual(status, 200)
        self.assertEqual(self.call("GET", "list/subjects")[1]["rows"][-1], chess)
        self.refuses(409, api.TOO_DARK, "PUT", f"subjects/{chess['id']}", {"color": "#204060"})
        self.assertEqual(self.call("PUT", f"subjects/{chess['id']}", {"color": "#ffe000"})[0], 200)
        self.refuses(400, api.INCOMPLETE, "PUT", f"subjects/{chess['id']}", {"colour": "red"})
        self.asks("حذف Chess؟", "DELETE", f"subjects/{chess['id']}")

    def test_remove_a_subject(self):
        self.by_hand()
        self.refuses(409, api.IN_USE["subjects"][0][2], "DELETE", f"subjects/{GREEK}")
        self.call("DELETE", f"lines/{10 + GREEK}?sure=1")
        self.refuses(409, api.SUBJECT_IN_TIMETABLE, "DELETE", f"subjects/{GREEK}")
        self.change("DELETE FROM sessions", "DELETE FROM lines WHERE level_id IS NULL")
        self.asks("حذف Greek؟ تحذف معها قاعدتها مع: Latin.", "DELETE", f"subjects/{GREEK}")
        self.assertEqual(self.one("SELECT count(*) FROM rules WHERE subject_a <> 3"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM subjects WHERE id = ?", LATIN), 1)


class Sets(Tiny, Web):
    """The lines 11 to 15 are of level 1, 21 and more of level 2. The set 1 has the subject MUSIC and the lines 11, 12, 21."""

    def setUp(self):
        super().setUp()
        self.change("INSERT INTO sets (id, name) VALUES (1, 'One'), (2, 'Two')",
                    f"INSERT INTO members (set_id, subject_id) VALUES (1, {MUSIC})",
                    "INSERT INTO members (set_id, line_id) VALUES (1, 11), (1, 12), (1, 21), (2, 11)",
                    "INSERT INTO rules (id, type, mode, set_a, choice, all_levels) VALUES (50, 'part', 'strict', 1, 'first', 0)",
                    "INSERT INTO rule_levels VALUES (50, 1)")

    def lines_of(self, set):
        return [row[0] for row in self.db.execute("SELECT line_id FROM members WHERE set_id = ? AND line_id ORDER BY 1", [set])]

    def copies_of(self, level, *lines):
        """The lines of this level that are as the given ones."""
        return [row[0] for row in self.db.execute(f"""SELECT c.id FROM lines c JOIN lines n USING (subject_id, label, minutes, count)
            WHERE c.level_id = ? AND n.id IN ({', '.join(map(str, lines))}) ORDER BY 1""", [level])]

    def test_changed_line_stays(self):
        self.assertEqual(self.call("PUT", "lines/11", {"label": "Other", "minutes": 40, "count": 2, "subject_id": LATIN})[0], 200)
        self.assertEqual((self.lines_of(1), self.lines_of(2)), ([11, 12, 21], [11]))

    def test_removed_line_leaves(self):
        self.assertEqual(self.call("DELETE", "lines/11?sure=1")[0], 200)
        self.assertEqual((self.lines_of(1), self.lines_of(2)), ([12, 21], []))
        self.assertEqual(self.one("SELECT count(*) FROM sets"), 2)  # an empty set stays, and its rules

    def test_removed_line_of_the_timetable_leaves(self):
        self.by_hand()
        self.db.commit()
        self.assertEqual(self.call("DELETE", "lines/12?sure=1")[0], 200)
        self.assertEqual(self.one("SELECT count(*) FROM lines WHERE id = 12 AND level_id IS NULL"), 1)
        self.assertEqual(self.lines_of(1), [11, 21])

    def test_removed_subject_leaves(self):
        self.change(f"DELETE FROM lines WHERE subject_id = {MUSIC}",
                    f"INSERT INTO rules (id, type, mode, subject_a) VALUES (51, 'days', 'strict', {MUSIC})")
        self.assertEqual(self.call("DELETE", f"subjects/{MUSIC}?sure=1")[0], 200)
        self.assertEqual(self.one("SELECT count(*) FROM members WHERE subject_id"), 0)
        self.assertEqual(self.one("SELECT group_concat(id) FROM rules WHERE id >= 50"), "50")

    def test_removed_level(self):
        self.change("DELETE FROM groups WHERE level_id = 1")
        self.assertEqual(self.call("DELETE", "levels/1?sure=1")[0], 200)
        self.assertEqual(self.lines_of(1), [21])
        # The rule was for this level only: now it is for none, not for all.
        self.assertEqual(self.one("SELECT all_levels FROM rules WHERE id = 50"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM rule_levels"), 0)

    def test_new_level_gets_the_members(self):
        self.assertEqual(self.call("POST", "hours/level", {"name": "Green", "like": 1})[0], 200)
        new = self.one("SELECT max(id) FROM levels")
        self.assertEqual(self.lines_of(1), [11, 12, 21, *self.copies_of(new, 11, 12)])
        self.assertEqual(self.lines_of(2), [11, *self.copies_of(new, 11)])
        self.assertEqual(self.one("SELECT group_concat(level_id) FROM rule_levels"), f"1,{new}")

    def test_copied_hours_bring_the_members(self):
        self.assertEqual(self.call("POST", "hours/copy?sure=1", {"source": 1, "target": 2})[0], 200)
        self.assertEqual(self.lines_of(1), [11, 12, *self.copies_of(2, 11, 12)])
        self.assertEqual(self.lines_of(2), [11, *self.copies_of(2, 11)])

    def test_day_of_a_rule_is_not_removed(self):
        self.change(f"INSERT INTO rules (id, type, mode, subject_a) VALUES (51, 'days', 'strict', {CALC})",
                    "INSERT INTO days (id, name, pos) VALUES (60, 'Extra', 60)", "INSERT INTO rule_days VALUES (51, 60)")
        status, data = self.call("DELETE", "days/60?sure=1")
        self.assertEqual(status, 409)
        self.assertIn("بعض القواعد", data["error"])


class Upgrade(Tiny):
    def test_file_of_version_3_keeps_its_timetable(self):
        self.by_hand()
        self.db.commit()
        self.drop_rules()
        self.db.commit()
        self.db.execute("PRAGMA foreign_keys = OFF")
        schema = self.one("SELECT sql FROM sqlite_master WHERE name = 'lines'")
        old = schema.replace("TABLE lines", "TABLE old").replace("level_id INTEGER REFERENCES", "level_id INTEGER NOT NULL REFERENCES")
        self.assertIn("NOT NULL REFERENCES levels", old)
        columns = "id, level_id, subject_id, label, minutes, count"
        for sql in (old, f"INSERT INTO old ({columns}, morning) SELECT {columns}, morning FROM lines", "DROP TABLE lines",
                    "ALTER TABLE old RENAME TO lines"):
            self.db.execute(sql)
        self.db.commit()
        self.refused("UPDATE lines SET level_id = NULL")
        self.db.rollback()
        self.db.execute("DROP TABLE busy")  # of version 12
        for table in ("saved_sessions", "saved_links", "saved"):  # of version 10
            self.db.execute(f"DROP TABLE {table}")
        self.db.execute("ALTER TABLE subjects DROP COLUMN edge_rule")
        self.db.execute("ALTER TABLE kinds DROP COLUMN words")
        self.db.execute("ALTER TABLE kinds DROP COLUMN free_afternoon")
        self.db.execute("ALTER TABLE kinds DROP COLUMN no_holes")
        self.db.execute("DROP TRIGGER sessions_delete")
        self.db.execute("DROP TABLE moves")
        self.db.execute("PRAGMA user_version = 3")

        def rows():
            return [[tuple(row) for row in self.db.execute(sql)]
                    for sql in (f"SELECT {columns} FROM lines ORDER BY id", "SELECT * FROM sessions ORDER BY id")]

        before = rows()
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.one("PRAGMA user_version"), db.VERSION)
        self.assertEqual(rows(), before)
        self.assertEqual(check(self.db), [])
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.db.execute("UPDATE lines SET level_id = NULL WHERE id = 11")
        self.refused("UPDATE lines SET level_id = 99")
        self.refused("DELETE FROM lines WHERE id = 11")
