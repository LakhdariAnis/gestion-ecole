from ecole import compare
from tests import test_saved
from tests.test_check import Tiny
from tests.test_server import Web


class Compare(Tiny, Web):
    save = test_saved.Saved.save
    listed = test_saved.Saved.listed

    def setUp(self):
        super().setUp()
        self.by_hand()
        self.id = self.save("A")

    def changed(self):
        since, = self.call("GET", "sheets")[1]["since"]
        return {kind: {key: len(ids) for key, ids in since[kind].items()} for kind in ("groups", "teachers")}

    def compared(self):
        status, data = self.call("GET", f"saved/{self.id}/compare")
        self.assertEqual(status, 200, data)
        return data

    def swap(self, group, one, other):
        """Two sessions of one day change their starts."""
        ids = [self.db.execute("SELECT id FROM sessions WHERE group_id = ? AND day_id = 1 AND start = ?",
                               [group, start]).fetchone()[0] for start in (one, other)]
        self.change(f"UPDATE sessions SET start = {other} WHERE id = {ids[0]}",
                    f"UPDATE sessions SET start = {one} WHERE id = {ids[1]}")

    def test_nothing_changed(self):
        self.assertEqual(self.changed(), {"groups": {}, "teachers": {}})
        self.assertEqual(self.compared(), {"sentence": compare.SAME.format(name="A")})

    def test_two_equal_sessions_that_changed_places(self):
        self.swap(1, 550, 660)  # Calc and Calc
        self.assertEqual(self.changed(), {"groups": {}, "teachers": {}})

    def test_one_swap(self):
        self.swap(1, 500, 550)  # Greek and Calc: the group, its teacher, and the teacher of Greek
        self.assertEqual(self.changed(), {"groups": {"1": 2}, "teachers": {"1-1": 2, "40": 1}})
        found = self.compared()
        self.assertEqual(found["sheets"], 3)
        self.assertEqual(found["groups"], [{"title": "Red A", "lines": [
            "Greek: Uno 8:20 ← Uno 9:10", "Calc: Uno 9:10 ← Uno 8:20"]}])
        self.assertEqual(found["teachers"], [])

    def test_new_name_of_a_teacher(self):
        self.change("UPDATE teachers SET name = 'Other' WHERE id = 1")
        self.assertEqual(self.changed(), {"groups": {"1": 0}, "teachers": {"1-1": 0}})
        self.assertEqual(self.compared()["teachers"], [compare.NEW_NAME.format(old="Teacher 1", new="Other")])
        self.change("UPDATE teachers SET name = 'Music man' WHERE id = 30")  # only on their own sheet
        self.assertEqual(self.changed()["teachers"], {"1-1": 0, "30": 0})

    def test_new_name_of_a_group(self):
        self.change("UPDATE groups SET name = 'Z' WHERE id = 2")
        self.assertEqual(sorted(self.changed()["teachers"]), ["2-2", "30", "40", "50"])

    def test_group_that_is_gone(self):
        self.change("DELETE FROM groups WHERE id = 2")
        self.assertEqual(self.compared()["groups"], [{"title": "Red B", "lines": [compare.NO_SHEET]}])

    def test_table_without_sheets(self):
        self.change("UPDATE saved SET sheets = NULL")
        self.assertEqual(self.compared(), {"sentence": compare.NOT_KEPT})
        self.assertEqual(self.call("GET", "sheets")[1]["since"], [])
