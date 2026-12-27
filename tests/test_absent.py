from ecole import api
from tests.test_check import Tiny
from tests.test_server import Web


class Absent(Tiny, Web):
    def setUp(self):
        super().setUp()
        self.by_hand()

    def day(self, teacher, day):
        status, answer = self.call("GET", f"absent/{teacher}/{day}")
        self.assertEqual(status, 200, answer)
        return answer["sessions"]

    def test_free_are_those_without_a_session(self):
        sessions = self.db.execute("""
            SELECT k.teacher_id, s.day_id, s.start, s.start + s.minutes AS end FROM sessions s
            JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id
            JOIN links k ON k.group_id = s.group_id AND k.kind_id = j.kind_id ORDER BY s.start""").fetchall()
        teachers = {row[0] for row in self.db.execute("SELECT id FROM teachers")}
        seen = 0
        for teacher in teachers:
            for day in (1, 2, 3):
                mine = [s for s in sessions if (s["teacher_id"], s["day_id"]) == (teacher, day)]
                shown = self.day(teacher, day)
                self.assertEqual(len(shown), len(mine))
                for one, s in zip(shown, mine):
                    busy = {o["teacher_id"] for o in sessions
                            if o["day_id"] == day and o["start"] < s["end"] and s["start"] < o["end"]}
                    self.assertEqual({t["id"] for t in one["free"]}, teachers - busy)
                    seen += 1
        self.assertEqual(seen, len(sessions))

    def test_order_and_words(self):
        # Teacher 1 on the first day: the second session, Calc at 9:10, while group A of Blue has Calc with teacher 3.
        first = self.day(1, 1)[0]
        self.assertEqual((first["time"], first["group"], first["subject"]), ("9:10 - 10:00", "Red A", "Calc"))
        free = {t["id"]: t for t in first["free"]}
        self.assertTrue(free[2]["same"])
        self.assertEqual(first["free"][0]["id"], 2)
        self.change("UPDATE teachers SET free_day_id = 1 WHERE id = 50")
        with self.db:
            self.db.execute("INSERT INTO busy (teacher_id, day_id, start, end, mode) VALUES (2, 1, 500, 600, 'preferred')")
        free = self.day(1, 1)[0]["free"]
        words = [t["word"] for t in free]
        self.assertEqual(words, sorted(words, key=bool))  # those with a word come last
        self.assertEqual({t["id"]: t["word"] for t in free}[2], "وقت لا يعمل فيه")
        self.assertEqual({t["id"]: t["word"] for t in free}[50], "يوم راحة")

    def test_choices_and_wrong_address(self):
        status, answer = self.call("GET", "absent")
        self.assertEqual((status, answer["problem"], [d["name"] for d in answer["days"]]), (200, None, ["Uno", "Due", "Tre"]))
        for path in ("absent/999/1", "absent/1/4", "absent/1", "absent/a/b"):
            self.refuses(404, api.GONE, "GET", path)
