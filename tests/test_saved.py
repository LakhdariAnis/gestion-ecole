from ecole import compare, db, saved, settings
from tests import test_copies
from tests.test_check import Tiny
from tests.test_server import Web
from unittest import mock


class Saved(Tiny, Web):
    def rows(self):
        return ([tuple(r) for r in self.db.execute(
                    "SELECT group_id, line_id, day_id, start, minutes, locked FROM sessions ORDER BY 1, 2, 3, 4")],
                [tuple(r) for r in self.db.execute("SELECT * FROM links ORDER BY 1, 2")])

    def listed(self):
        return self.call("GET", "saved")[1]

    def save(self, name):
        self.assertEqual(self.call("POST", "saved", {"name": name}), (200, {}))
        return self.listed()["rows"][0]["id"]

    def open_(self, id):
        status, data = self.call("POST", f"saved/{id}/open", {})
        self.assertEqual(status, 200, data)
        return data["sentence"]

    def setUp(self):
        super().setUp()
        self.by_hand()
        self.change("UPDATE sessions SET locked = 1 WHERE group_id = 1 AND day_id = 1")
        self.a_rows = self.rows()
        self.a = self.save("A")
        self.assertFalse(self.listed()["unsaved"])
        self.change("UPDATE sessions SET day_id = 4 - day_id, locked = 0",
                    "UPDATE links SET teacher_id = 2 WHERE group_id = 1 AND kind_id = 1",
                    "DELETE FROM links WHERE group_id = 3 AND kind_id = 3")
        self.assertTrue(self.listed()["unsaved"])
        self.b_rows = self.rows()
        self.b = self.save("B")

    def test_open_gives_exactly_the_rows(self):
        self.assertEqual(self.open_(self.a), saved.OPENED.format(name="A"))
        self.assertEqual(self.rows(), self.a_rows)
        self.assertFalse(self.listed()["unsaved"])
        self.open_(self.b)
        self.assertEqual(self.rows(), self.b_rows)
        self.assertEqual(test_copies.names()[:2], ["saved", "saved"])

    def test_a_deleted_teacher_is_left_out_and_named(self):
        self.assertEqual(self.call("DELETE", "teachers/30?sure=1")[0], 200)
        # A new teacher may get the same id: it is another person.
        self.change("INSERT INTO teachers (id, name, kind_id) VALUES (30, 'New', 3)")
        sentence = self.open_(self.a)
        self.assertIn("Teacher 30", sentence)
        self.assertEqual(self.rows(), (self.a_rows[0], [r for r in self.a_rows[1] if r[2] != 30]))

    def test_a_deleted_group_and_line_are_left_out_and_named(self):
        self.change("DELETE FROM groups WHERE id = 2", "UPDATE lines SET level_id = NULL WHERE id = 23")
        sentence = self.open_(self.a)
        self.assertIn("Red B", sentence)
        self.assertIn("Music Blue A", sentence)
        self.assertEqual(self.rows()[0], [r for r in self.a_rows[0] if r[0] != 2 and r[1] != 23])

    def test_the_order_in_the_week_is_no_part_of_a_table(self):
        self.change("INSERT INTO lines (id, level_id, subject_id, label, minutes, count) VALUES (31, 1, 1, 'Tables', 50, 1)")
        self.order("strict", ["any"], {31: 1}, {11: 2})
        orders = self.orders()
        self.assertEqual(self.open_(self.a), saved.OPENED.format(name="A"))
        self.assertEqual((self.rows(), self.orders()), (self.a_rows, orders))
        self.assertFalse(self.listed()["unsaved"])
        self.assertEqual(self.call("GET", f"saved/{self.a}/compare"), (200, {"sentence": compare.SAME.format(name="A")}))
        self.assertNotEqual(self.call("GET", f"saved/{self.b}/compare")[1].get("groups", []), [])

    def test_names(self):
        self.refuses(409, "هذا الاسم موجود من قبل. اكتب اسما آخر.", "POST", "saved", {"name": " A "})
        self.refuses(409, "الاسم فارغ. اكتب الاسم ثم احفظ من جديد.", "PUT", f"saved/{self.a}", {"name": " "})
        self.assertEqual(self.call("PUT", f"saved/{self.a}", {"name": "C"}), (200, {}))
        self.assertEqual([r["name"] for r in self.listed()["rows"]], ["B", "C"])

    def test_delete_asks(self):
        self.asks(saved.DELETE.format(name="A"), "DELETE", f"saved/{self.a}")
        self.assertEqual([r["name"] for r in self.listed()["rows"]], ["B"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM saved_sessions WHERE saved_id = ?", [self.a]).fetchone()[0], 0)
        self.refuses(404, saved.GONE, "POST", f"saved/{self.a}/open", {})

    def test_refusals(self):
        with mock.patch.object(self.server.generator, "running", return_value=True):
            self.refuses(409, settings.BUSY, "POST", f"saved/{self.a}/open", {})
        self.change("DELETE FROM sessions")
        self.refuses(409, saved.NOTHING, "POST", "saved", {"name": "C"})
        self.assertFalse(self.listed()["unsaved"])
