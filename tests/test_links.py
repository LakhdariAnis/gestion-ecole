from ecole import api, assign, links
from tests.test_server import Web

HOME, SPORT, FRENCH, ENGLISH = "1234"  # teacher types of the starting values, as in the answers


class Links(Web):
    def page(self):
        status, page = self.call("GET", "distribution")
        self.assertEqual(status, 200)
        return page, {row["id"]: row for row in page["rows"]}

    def propose(self):
        return self.call("GET", "distribution/proposal")[1]

    def accept(self):
        status, page = self.call("POST", "distribution/proposal", self.propose()["changes"])
        self.assertEqual(status, 200, page)
        return page

    def dump(self):
        return list(self.db.iterdump())

    def test_boxes_of_a_level(self):
        page, rows = self.page()
        self.assertEqual((len(rows), [k["id"] for k in page["kinds"]]), (24, [1, 2, 3, 4]))
        self.assertEqual([sorted(rows[g]["teachers"]) for g in (1, 5, 13, 17)],  # preschool, years 1, 3 and 4
                         [[HOME], [HOME, SPORT], [HOME, SPORT, ENGLISH], [HOME, SPORT, FRENCH, ENGLISH]])
        self.assertEqual(rows[5]["teachers"][SPORT], {"id": None, "fixed": 0})
        self.call("DELETE", "links/1-1")
        self.assertEqual(self.page()[1][1]["teachers"], {HOME: {"id": None, "fixed": 0}})

    def test_groups_that_have_school_at_the_same_time(self):
        rows = self.page()[1]
        self.assertEqual(len(rows[1]["clash"]), 23)  # a single shift overlaps with all
        self.assertIn(8, rows[6]["clash"])
        self.assertNotIn(7, rows[6]["clash"])  # first and second group of the double shift
        with self.db:
            self.db.execute("UPDATE days SET active = 0")
        self.assertEqual(self.page()[1][1]["clash"], [])

    def test_proposal_is_saved_as_shown(self):
        before = self.dump()
        found = self.propose()
        self.assertEqual((len(found["changes"]), found["messages"]), (64, []))
        self.assertEqual(self.dump(), before)
        page = self.accept()
        self.assertEqual(page["messages"], [])
        self.assertEqual({t["hours"] for t in page["teachers"] if t["kind_id"] == 2}, {"17 سا"})
        self.assertEqual(self.propose(), {"changes": [], "messages": [], "advice": None})
        by_assign = assign.assign(self.db)
        self.assertEqual({r["id"]: r["room_id"] for r in page["rows"]}, {g["id"]: g["room_id"] for g in by_assign["groups"]})

    def test_two_groups_from_single_to_double(self):
        self.accept()
        for group, shift in ((13, 2), (17, 3)):
            self.assertEqual(self.call("PUT", f"groups/{group}", {"shift_id": shift})[0], 200)
        # Both still have a room of their own, so nothing is wrong. Now they take rooms that are in use.
        rows = self.page()[1]
        self.call("PUT", "groups/13", {"room_id": rows[1]["room_id"], "room_fixed": 0})
        [message] = self.page()[0]["messages"]
        self.assertEqual((message["level"], message["groups"]), ("stop", [1, 13]))
        for word in ("التحضيري أ", "السنة الثالثة أ", "يوم الأحد", "من 8:00 إلى 9:30"):
            self.assertIn(word, message["sentence"])
        self.assertEqual(self.accept()["messages"], [])

    def test_what_he_fixed_stays(self):
        self.accept()
        self.call("PUT", "groups/5", {"room_id": 1, "room_fixed": 1})
        self.call("PUT", "links/5-2", {"teacher_id": 26, "fixed": 1})
        self.call("PUT", "links/5-1", {"teacher_id": 6, "fixed": 1})
        self.assertIn("السنة الأولى أ، السنة الأولى ب", str(self.page()[0]["messages"]))
        page = self.accept()
        self.assertEqual(page["messages"], [])
        rows = {row["id"]: row for row in page["rows"]}
        self.assertEqual((rows[5]["room_id"], rows[5]["fixed"], rows[5]["teachers"][SPORT]), (1, 1, {"id": 26, "fixed": 1}))
        self.assertEqual((rows[5]["teachers"][HOME], rows[6]["teachers"][HOME]),
                         ({"id": 6, "fixed": 1}, {"id": 5, "fixed": 0}))  # they exchanged

    def test_changed_after_it_was_shown(self):
        self.accept()
        self.call("PUT", "groups/5", {"room_id": None, "room_fixed": 0})
        self.call("DELETE", "links/5-2")
        changes = self.propose()["changes"]
        self.assertEqual(len(changes), 2)
        for path, row in (("groups/5", {"room_id": 2, "room_fixed": 1}), ("links/5-2", None)):
            with self.subTest(path=path):
                if row:
                    self.call("PUT", path, row)
                else:
                    self.call("PUT", "groups/5", {"room_id": None, "room_fixed": 0})
                    self.call("POST", "links", {"group_id": 5, "kind_id": 2, "teacher_id": 25, "fixed": 1})
                before = self.dump()
                self.refuses(409, links.CHANGED, "POST", "distribution/proposal", changes)
                self.assertEqual(self.dump(), before)  # all or none

    def test_wrong_calls(self):
        change = {"group_id": 5, "kind_id": None, "old": None, "new": 1}
        for body in ({}, [1], [{}], [{**change, "new": "1"}], [{**change, "new": True}], [{**change, "x": 1}]):
            self.refuses(400, api.INCOMPLETE, "POST", "distribution/proposal", body)
        for wrong in ({"new": 99}, {"group_id": 99}, {"new": 1 << 70}, {"kind_id": 2, "new": 1}):
            self.refuses(409, links.CHANGED, "POST", "distribution/proposal", [{**change, **wrong}])
        self.refuses(404, api.UNKNOWN, "GET", "distribution/x")
        self.refuses(404, api.UNKNOWN, "DELETE", "distribution/proposal")

    def test_rooms_missing(self):
        with self.db:
            self.db.execute("DELETE FROM rooms WHERE id = 16")
        found = self.propose()
        messages = found["messages"]
        self.assertEqual(found["advice"], messages[0])
        self.assertTrue(messages[0].startswith(
            "الحجرات لا تكفي، العدد الناقص: حجرة واحدة. غيّر فوجين من الدوام الواحد إلى الدوامين. مثلا: "))
        for name in ("الدوامين: الفوج الأول", "الدوامين: الفوج الثاني"):  # one of each, or they cannot share a room
            self.assertIn(f"إلى «{name}»", messages[0])
        self.assertIn("بدون حجرة", messages[1])
        self.assertEqual(len(self.accept()["messages"]), 1)

    def test_empty_school(self):
        with self.db:
            for table in ("groups", "teachers", "rooms", "lines"):
                self.db.execute("DELETE FROM links")
                self.db.execute(f"DELETE FROM {table}")
        page = self.page()[0]
        self.assertEqual((page["rows"], page["messages"], self.propose()["changes"]), ([], [], []))


del Web
