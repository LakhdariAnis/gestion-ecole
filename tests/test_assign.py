import itertools
from collections import defaultdict
from unittest import mock

from ecole import assign
from tests.test_check import Tiny
from tests.test_db import Case

SPORT, FRENCH, ENGLISH = 2, 3, 4  # teacher types of the starting values


class Assign(Case):
    def assign(self, save=True, **options):
        self.found = assign.assign(self.db, save, **options)
        self.rooms = {g["id"]: g["room_id"] for g in self.found["groups"]}
        self.links = {(k["group_id"], k["kind_id"]): k["teacher_id"] for k in self.found["links"]}
        return self.found

    def change(self, *statements):
        with self.db:
            for sql in statements:
                self.assertGreater(self.db.execute(sql).rowcount, 0, sql)

    def hours(self, kind):
        return sorted(t["minutes"] / 60 for t in self.found["teachers"] if t["kind_id"] == kind)

    def dump(self):
        return list(self.db.iterdump())

    def in_one_room(self):
        """The pairs of groups that share a room, and whether their times overlap."""
        inside = defaultdict(list)
        for group in self.db.execute("SELECT * FROM groups WHERE room_id IS NOT NULL"):
            inside[group["room_id"]].append(group)
        for some in inside.values():
            for a, b in itertools.combinations(some, 2):
                yield a, b, self.one("""
                    SELECT count(*) FROM blocks a JOIN blocks b USING (day_id) WHERE a.start < b.end AND b.start < a.end
                    AND a.level_id = ? AND a.shift_id = ? AND b.level_id = ? AND b.shift_id = ?""",
                    a["level_id"], a["shift_id"], b["level_id"], b["shift_id"])

    def right_rooms(self):
        self.assertEqual([(a["id"], b["id"]) for a, b, overlap in self.in_one_room() if overlap], [])


class Seed(Assign):
    def test_starting_values(self):
        rooms = self.assign()["rooms"]
        self.assertEqual((rooms["total"], rooms["used"], rooms["missing"], rooms["exact"], rooms["message"]),
                         (16, 16, 0, True, ""))
        self.assertEqual(self.hours(SPORT), [17, 17])
        self.assertEqual(self.hours(FRENCH), [6, 7, 7])
        self.assertEqual(self.hours(ENGLISH), [11, 11])
        self.assertEqual(self.found["missing"], [])
        self.right_rooms()
        saved = {g["id"]: g["room_id"] for g in self.db.execute("SELECT * FROM groups")}
        self.assertEqual(saved, self.rooms)
        self.assertNotIn(None, saved.values())
        links = {(k["group_id"], k["kind_id"]): k["teacher_id"] for k in self.db.execute("SELECT * FROM links")}
        self.assertEqual(links, self.links)

    def test_few_levels(self):
        self.assign()
        level = {g["id"]: g["level_id"] for g in self.db.execute("SELECT * FROM groups")}
        teachers = [t for t in self.found["teachers"] if t["kind_id"] == SPORT]
        self.assertEqual(sum(len({level[g] for g in t["groups"]}) for t in teachers), 6)  # 17 h need 3 levels each

    def test_preview_saves_nothing(self):
        before = self.dump()
        preview = self.assign(save=False)
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.assign(), preview)

    def test_again_changes_nothing(self):
        self.assign()
        before = self.dump()
        self.assign()
        self.assertEqual(self.dump(), before)

    def test_years_2_and_5_never_share(self):
        """Year 2 in the first shift of two and year 5 in the second would fit on every day but Thursday."""
        year = {r["id"]: r["level_id"] for r in self.db.execute("SELECT * FROM groups")}
        self.change("UPDATE groups SET shift_id = 2 WHERE level_id = 2", "UPDATE groups SET shift_id = 3 WHERE level_id = 5")
        for rooms in (16, 24):
            self.db.executemany("INSERT OR IGNORE INTO rooms (id, name) VALUES (?, ?)", [(n, f"R{n}") for n in range(rooms)])
            self.db.commit()
            self.assign()
            self.right_rooms()
            shared = [{year[a["id"]], year[b["id"]]} for a, b, _ in self.in_one_room()]
            self.assertTrue(shared)
            self.assertNotIn({2, 5}, shared)


class Missing(Assign):
    def try_changes(self):
        """The proposed shifts really make all groups fit."""
        with self.db:
            for c in self.found["rooms"]["changes"]:
                self.db.execute("UPDATE groups SET shift_id = ? WHERE id = ?", (c["shift_id"], c["group_id"]))
        self.assertEqual(self.assign()["rooms"]["missing"], 0)
        self.right_rooms()

    def test_15_rooms(self):
        self.change("DELETE FROM rooms WHERE id = 16")
        rooms = self.assign()["rooms"]
        self.assertEqual((rooms["missing"], rooms["exact"], len(rooms["changes"])), (1, True, 2))
        self.assertEqual(rooms["message"], "الحجرات لا تكفي، العدد الناقص: حجرة واحدة. غيّر فوجين من الدوام الواحد إلى الدوامين.")
        self.assertEqual(list(self.rooms.values()).count(None), 1)  # all others have their room
        self.right_rooms()
        self.try_changes()

    def test_14_rooms(self):
        self.change("DELETE FROM rooms WHERE id > 14")
        self.assertEqual(self.assign()["rooms"]["message"],
                         "الحجرات لا تكفي، العدد الناقص: حجرتان. غيّر 4 أفواج من الدوام الواحد إلى الدوامين.")
        self.try_changes()

    def test_change_between_the_two_shifts(self):
        self.change("UPDATE groups SET shift_id = 2")  # nobody in the second one
        self.assertEqual(self.assign()["rooms"]["message"],
                         "الحجرات لا تكفي، العدد الناقص: 8 حجرات. غيّر 8 أفواج من الدوامين: الفوج الأول إلى الدوامين: الفوج الثاني.")
        self.try_changes()

    def test_no_shift_helps(self):
        self.change("DELETE FROM rooms WHERE id > 5")
        rooms = self.assign()["rooms"]
        self.assertEqual((rooms["missing"], rooms["changes"]), (11, None))
        self.assertEqual(rooms["message"], "الحجرات لا تكفي، العدد الناقص: 11 حجرة. أضف حجرات.")

    def test_time_is_up(self):
        self.change("DELETE FROM rooms WHERE id = 16")
        rooms = self.assign(seconds=0)["rooms"]
        self.assertEqual((rooms["exact"], rooms["message"], rooms["changes"]), (False, assign.NO_TIME, None))
        self.right_rooms()

    def test_no_rooms_and_no_groups(self):
        self.change("DELETE FROM rooms")
        self.assertEqual(self.assign()["rooms"]["missing"], 16)
        self.change("DELETE FROM groups")
        self.assertEqual(self.assign()["rooms"]["missing"], 0)


class Fixed(Assign):
    def test_room(self):
        self.change("UPDATE groups SET room_id = 9, room_fixed = 1 WHERE id = 24",
                    "UPDATE groups SET room_id = 1, room_fixed = 1 WHERE id = 6")
        self.assertEqual(self.assign()["rooms"]["missing"], 0)
        self.assertEqual((self.rooms[24], self.rooms[6]), (9, 1))
        self.assertEqual(self.one("SELECT group_concat(id) FROM groups WHERE room_fixed"), "6,24")
        self.right_rooms()

    def test_rooms_that_overlap_stay_and_are_shown(self):
        self.change("UPDATE groups SET room_id = 3, room_fixed = 1 WHERE id IN (1, 2)")
        use = self.assign()["rooms"]["use"]
        self.assertEqual([(u["id"], u["groups"]) for u in use if u["clash"]], [(3, [1, 2])])

    def test_link(self):
        self.change("INSERT INTO links VALUES (5, 2, 25, 1), (6, 2, 25, 1), (21, 3, 27, 1), (22, 3, 27, 1), (23, 3, 27, 1)")
        self.assign()
        self.assertEqual({self.links[g, SPORT] for g in (5, 6)}, {25})
        self.assertEqual({self.links[g, FRENCH] for g in (21, 22, 23)}, {27})
        self.assertEqual(self.hours(SPORT), [17, 17])
        self.assertEqual(self.hours(FRENCH), [5, 6, 9])
        self.assertEqual(self.one("SELECT count(*) FROM links WHERE fixed"), 5)


class Changes(Assign):
    def setUp(self):
        super().setUp()
        self.assign()
        self.before = self.rooms, self.links

    def test_rooms_stay_when_one_group_changes(self):
        self.change("INSERT INTO rooms (id, name) VALUES (17, 'R17')", "UPDATE groups SET shift_id = 1 WHERE id = 6")
        self.assign()
        moved = {g for g in self.rooms if self.rooms[g] != self.before[0][g]}
        self.assertEqual(len(moved), 1)
        self.right_rooms()

    def test_new_group(self):
        self.change("INSERT INTO groups (id, level_id, name, shift_id) VALUES (25, 5, 'ه', 1)")
        self.assign()
        self.assertEqual(self.found["missing"], [{"kind_id": 1, "name": "أستاذ اللغة العربية", "groups": [25]}])
        self.assertLessEqual({(25, SPORT), (25, FRENCH), (25, ENGLISH)}, self.links.keys())
        self.assertEqual(self.found["rooms"]["missing"], 1)
        self.change("INSERT INTO teachers (id, name, kind_id) VALUES (40, 'Nour', 1)", "INSERT INTO rooms (name) VALUES ('R17')")
        self.assign()
        self.assertEqual((self.links[25, 1], self.found["missing"], self.found["rooms"]["missing"]), (40, [], 0))
        self.assertEqual({g: r for g, r in self.rooms.items() if g != 25}, self.before[0])

    def test_removed_teacher(self):
        self.change("DELETE FROM links WHERE teacher_id IN (5, 25)", "DELETE FROM teachers WHERE id IN (5, 25)")
        self.assign()
        self.assertEqual(self.found["missing"], [{"kind_id": 1, "name": "أستاذ اللغة العربية", "groups": [5]}])
        self.assertEqual(self.hours(SPORT), [34])
        self.change("DELETE FROM links WHERE teacher_id = 26", "DELETE FROM teachers WHERE id = 26")
        self.assign()
        self.assertEqual([(m["kind_id"], len(m["groups"])) for m in self.found["missing"]], [(1, 1), (SPORT, 20)])

    def test_preschool_gets_a_teacher_without_hours(self):
        self.change("DELETE FROM links WHERE group_id = 1")
        self.assign()
        self.assertEqual(self.links[1, 1], 1)
        self.assertEqual({k for g, k in self.links if g == 1}, {1})

    def test_subject_that_a_level_does_not_have_any_more(self):
        self.change("DELETE FROM lines WHERE level_id = 4 AND subject_id = 10")
        self.assign()
        self.assertFalse({(g, FRENCH) for g in (17, 18, 19, 20)} & self.links.keys())

    def test_failed_save_changes_nothing(self):
        self.change("UPDATE groups SET shift_id = 1 WHERE id = 6", "DELETE FROM links WHERE kind_id = 2")
        before = self.dump()
        broken = [{"group_id": 5, "kind_id": 2, "teacher_id": 999, "fixed": 0}], [], []
        with mock.patch.object(assign, "_teachers", return_value=broken), self.assertRaises(assign.db.sqlite3.IntegrityError):
            self.assign()
        self.assertEqual(self.dump(), before)


class OtherSchool(Tiny, Assign):
    def test_three_groups_in_one_room(self):
        self.change("INSERT INTO shifts (id, name, pos) VALUES (3, 'Night', 3)",
                    """INSERT INTO blocks (level_id, shift_id, day_id, period, start, end)
                       SELECT level_id, 3, day_id, 1, start + 600, end + 600 FROM blocks WHERE shift_id = 1""",
                    "UPDATE groups SET shift_id = 3, room_id = NULL WHERE id = 3", "DELETE FROM rooms WHERE id = 2")
        self.assertEqual(self.assign()["rooms"]["missing"], 0)
        self.assertEqual(self.rooms, {1: 1, 2: 1, 3: 1})
        self.right_rooms()

    def test_a_day_off_does_not_count(self):
        self.change("UPDATE groups SET shift_id = 1, room_id = NULL", "UPDATE days SET active = 0")
        self.change("DELETE FROM rooms WHERE id = 2")
        self.assertEqual(self.assign()["rooms"]["missing"], 0)


del Tiny, Case, Assign
