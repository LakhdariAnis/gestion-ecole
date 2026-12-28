import json
import subprocess
import sys
import time

from ecole import api, assign, db, reasons, solve
from ecole.reasons import reason
from tests.test_check import CALC, GREEK, LATIN, MUSIC, NEXT_DAY, PLACE, READ, SAME_DAY, Tiny
from tests.test_db import Case


class Quick(Tiny):
    def found(self):
        """Without the ids of the groups, which have their own tests."""
        return [r._replace(groups=()) for r in reasons.find(self.db)]

    def finds(self, *expected):
        self.assertEqual(self.found(), list(expected))

    def count(self, level, subject, count):
        self.change(f"UPDATE lines SET count = {count} WHERE id = {level * 10 + subject}")

    def test_right_school(self):
        self.finds()

    def test_nothing_to_do(self):
        self.change("UPDATE levels SET has_timetable = 0")
        self.finds(reason("nothing"))

    def test_no_teacher(self):
        self.change("DELETE FROM links WHERE group_id > 1 AND kind_id = 5")
        self.finds(reason("teacher", n="فوجان", kind="Kind 5", groups="Red B، Blue A"))
        self.assertEqual(reasons.find(self.db)[0], (
            "stop", "فوجان بدون «Kind 5»: Red B، Blue A. الحل: اختر أستاذا لكل فوج، أو أضف أستاذا.", "links", (2, 3)))

    def test_no_room(self):
        self.change("UPDATE groups SET room_id = NULL WHERE id = 2")
        self.finds(reason("room", n="فوج واحد", groups="Red B"))

    def test_shift_without_times(self):
        self.change("DELETE FROM blocks WHERE shift_id = 2 AND level_id = 1")
        self.finds(reason("shift", level="Red", shift="Late", groups="Red B"))

    def test_all_days_off(self):
        self.change("UPDATE days SET active = 0")
        self.assertEqual({r.page for r in reasons.find(self.db)}, {"days"})

    def test_hours_that_fit_no_shift(self):
        self.count(1, READ, 5)
        self.finds(*(reason("hours", level="Red", hours="10 سا و50 د", shift=shift, time="10 سا")
                     for shift in ("Early", "Late")))

    def test_times_of_one_shift(self):
        self.change("UPDATE blocks SET end = 1000 WHERE start = 910 AND day_id = 3 AND level_id = 1")
        found = reason("times", level="Red", hours="10 سا", shift="Late", time="9 سا و50 د")
        self.finds(found)
        self.assertIn("Red: مجموع الحصص 10 سا، لكن وقت Late 9 سا و50 د.", found.sentence)

    def test_two_groups_in_one_room(self):
        self.change("UPDATE groups SET room_id = 1 WHERE id = 3")
        words = {"room": "Room 1", "a": "Red A", "b": "Blue A", "day": "Uno", "start": "8:20", "end": "10:00"}
        self.finds(reason("same_room_often", **words))
        self.change("DELETE FROM blocks WHERE level_id = 2 AND (day_id > 1 OR start > 500)",
                    "UPDATE levels SET has_timetable = 0 WHERE id = 2")  # it still needs its room
        self.finds(reason("same_room", **words))

    def test_groups_of_a_message(self):
        self.change("UPDATE groups SET room_id = 1 WHERE id = 3", "DELETE FROM links WHERE group_id = 2 AND kind_id = 4",
                    "INSERT INTO teachers (id, name, kind_id) VALUES (41, 'Teacher 41', 4)")
        self.assertEqual([(r.page, r.groups) for r in reasons.find(self.db)], [("links", (2,)), ("links", (1, 3))])
        self.change("INSERT INTO links (group_id, kind_id, teacher_id) VALUES (2, 4, 40)",
                    "UPDATE groups SET room_id = NULL WHERE id = 3")
        self.assertEqual([r.groups for r in reasons.find(self.db)], [(3,), (1, 2)])  # no room, uneven hours

    def test_homeroom_teacher_with_two_groups(self):
        kind, teacher = self.db.execute("SELECT kind_id, teacher_id FROM links WHERE group_id = 1 AND kind_id = 1").fetchone()
        self.change(f"UPDATE links SET teacher_id = {teacher} WHERE group_id = 2 AND kind_id = {kind}")
        self.assertIn(reason("homeroom_twice", teacher=self.one("SELECT name FROM teachers WHERE id = ?", teacher),
                             kind="Home", n="فوجان", groups="Red A، Red B"), self.found())

    def test_teacher_with_too_many_hours(self):
        # Latin of three groups at once: 4 sessions a day, and one day is free.
        self.change(f"DELETE FROM rules WHERE id <> {PLACE}", "UPDATE groups SET shift_id = 1, room_id = 2",
                    "UPDATE groups SET shift_id = 2 WHERE id = 2", "UPDATE subjects SET max_per_day = 4 WHERE id = 5")
        self.count(1, LATIN, 4), self.count(1, CALC, 1)
        self.count(2, LATIN, 5), self.count(2, CALC, 1)
        words = {"teacher": "Teacher 50", "hours": "7 سا و30 د", "shifts": " مع أفواج (Early)"}
        self.assertIn(reason("too_much_free_day", **words, time="6 سا و40 د"), self.found())
        self.change("UPDATE kinds SET free_day = 'preferred'")
        self.assertNotIn("Teacher 50", str(reasons.find(self.db)))
        self.change("UPDATE groups SET shift_id = 1")
        self.assertIn(reason("too_much", **words | {"hours": "10 سا و50 د", "shifts": ""}, time="10 سا"),
                      self.found())

    def test_too_many_sessions(self):
        self.count(2, CALC, 7), self.count(2, READ, 3)
        self.finds(reason("many_sessions", level="Blue", subject="Calc", n="7 حصص", shift="Early", days="3 أيام",
                          most="حصتان"))

    def test_two_subjects_not_on_one_day(self):
        self.count(1, LATIN, 2), self.count(1, CALC, 3)
        words = {"level": "Red", "a": "Greek", "b": "Latin", "needed": "4 أيام", "shift": "Early", "days": "3 أيام"}
        self.finds(reason("two_subjects", **words))
        self.change(f"UPDATE rules SET mode = 'preferred' WHERE id = {SAME_DAY}")
        self.finds()

    def test_many_sessions_at_the_ends(self):
        """Side by side they share an end, so their number alone proves nothing."""
        self.count(2, CALC, 6), self.count(2, READ, 4)
        self.add("place", "strict", CALC, choice="either")
        self.finds()

    def test_too_many_hard_sessions(self):
        self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910)")
        row = self.hard("strict", 21, 22)  # 10 sessions, 6 places
        self.finds(reason("first_period", level="Blue", a=db.HARD, hours="8 سا و20 د", shift="Early", time="5 سا"))
        self.assertIn("Blue: الحصص الصعبة 8 سا و20 د، لكن الفترة الأولى في Early 5 سا فقط.", self.found()[0].sentence)
        self.change(f"UPDATE rules SET mode = 'preferred' WHERE id = {row}")
        self.finds()

    def test_too_many_days_to_alternate(self):
        row = self.add("not_next_day", "strict", CALC, READ)
        words = {"level": "Blue", "shift": "Early", "most": "يومان", "needed": "3 أيام"}
        self.finds(reason("alternate_days", subject="Calc", **words), reason("alternate_days", subject="Read", **words))
        self.change(f"UPDATE rules SET mode = 'preferred' WHERE id = {row}")
        self.finds()

    def test_long_session(self):
        self.change("UPDATE lines SET minutes = 150, count = 1 WHERE id = 21", "UPDATE lines SET count = 7 WHERE id = 22",
                    "UPDATE subjects SET max_per_day = 3")
        self.finds(reason("long", level="Blue", subject="Calc", minutes="2 سا و30 د", shift="Early", time="1 سا و40 د"))

    def test_uneven_hours(self):
        self.change("INSERT INTO teachers (id, name, kind_id) VALUES (41, 'Teacher 41', 4)")
        self.finds(reason("uneven", kind="Kind 4", a="Teacher 40", most="3 سا و20 د", b="Teacher 41", least="0 سا"))
        self.assertEqual(reasons.find(self.db)[0].level, "warning")
        self.change("UPDATE links SET teacher_id = 41 WHERE group_id = 2 AND kind_id = 4")
        self.finds()

    def test_arabic(self):
        self.assertEqual([reasons.hours(n) for n in (0, 45, 60, 1350)], ["0 سا", "45 د", "1 سا", "22 سا و30 د"])
        self.assertEqual([api.counted(n, "sessions") for n in (1, 2, 3, 10, 11, 100)],
                         ["حصة واحدة", "حصتان", "3 حصص", "10 حصص", "11 حصة", "100 حصة"])
        self.assertEqual([api.counted(n, "days") for n in (1, 2, 3, 11)], ["يوم واحد", "يومان", "3 أيام", "11 يوما"])
        self.assertEqual(reasons._names("abcd"), "a، b، c، d")
        self.assertEqual(reasons._names("abcde"), "a، b، c، d، وغيرها")


class Solver(Tiny):
    """What the solver says after it stopped."""

    count = Quick.count

    def explains(self, *expected, seconds=20):
        data = solve.read(self.db)
        with self.assertRaises(solve.Stopped) as caught:
            solve.Run(data, seconds).timetable()
        self.assertEqual(solve.why(caught.exception, data, seconds, 1, 1), list(expected))

    def test_busy(self):
        self.change("INSERT INTO busy (teacher_id, day_id, start, end) VALUES (1, 1, 500, 710)")
        self.explains(reason("relax_busy", teacher="Teacher 1", day="Uno"))

    def test_free_day(self):
        self.change(f"DELETE FROM rules WHERE id <> {PLACE}")
        self.count(1, GREEK, 3), self.count(1, CALC, 3)
        self.assertEqual(reasons.find(self.db), [])
        self.explains(reason("relax_free_day", kind="Kind 4"))

    def test_chosen_free_day(self):
        self.change("UPDATE teachers SET free_day_id = 1 WHERE id = 40")  # Greek needs days 1 and 3
        self.explains(reason("relax_chosen_day", teacher="Teacher 40", day="Uno"), reason("relax_free_day", kind="Kind 4"))

    def test_teacher(self):
        self.change("UPDATE groups SET shift_id = 1")
        self.count(1, MUSIC, 2), self.count(1, CALC, 3), self.count(2, MUSIC, 2), self.count(2, CALC, 4)
        self.explains(reason("relax_free_day", kind="Kind 3"), reason("relax_teacher", teacher="Teacher 30", n="3 أفواج"))

    def rule(self, type, choice, a, b=None):
        return reason("relax_rule", rule=api.rule_sentence(type, choice, a, b))

    def test_place(self):
        self.add("next", "strict", CALC, MUSIC), self.add("next", "strict", MUSIC, LATIN)  # in the middle of its day
        self.explains(self.rule("place", "either", "Music"))

    def test_hard_sessions(self):
        self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910)", f"DELETE FROM rules WHERE id <> {PLACE}")
        self.hard("strict", 15)  # Latin of Red has one session, always after another one that needs the second period
        self.add("part", "strict", GREEK, choice="second"), self.add("next", "strict", GREEK, LATIN)
        self.explains(self.rule("part", "first", db.HARD))

    def test_same_day(self):
        self.change(f"DELETE FROM rules WHERE id = {NEXT_DAY}")
        self.count(1, LATIN, 2), self.count(1, CALC, 3)
        self.explains(self.rule("not_same_day", "", "Greek", "Latin"))

    def test_not_next_day(self):
        self.change(f"DELETE FROM rules WHERE id = {SAME_DAY}", "UPDATE kinds SET free_day = 'off'")
        self.count(1, GREEK, 3), self.count(1, CALC, 3)
        self.explains(self.rule("not_next_day", "", "Greek", "Latin"))

    def test_locked(self):
        self.by_hand()
        self.change("UPDATE lines SET count = 3 WHERE id = 22", "UPDATE lines SET count = 7 WHERE id = 21",
                    "UPDATE subjects SET max_per_day = 3", "UPDATE sessions SET locked = 1 WHERE line_id = 22")
        with self.assertRaises(solve.Stopped) as caught:
            solve.Run(solve.read(self.db), 20).timetable()
        data = solve.read(self.db)
        found = solve.blame(data | {"groups": [g for g in data["groups"] if g["id"] == 3]}, 20, 1, alone=True)
        self.assertEqual([s["line_id"] for s in found], [22] * 4)  # any 4 of the 5: 3 are allowed
        [found] = solve.why(caught.exception, solve.read(self.db), 20, 1, 1)
        self.assertIn("الحصص المثبتة معا: Blue A يوم ", found.sentence)

    def test_locked_sessions_that_cannot_stay_together(self):
        self.by_hand()
        self.change("UPDATE sessions SET locked = 1 WHERE group_id = 3 OR group_id = 1 AND day_id = 2 AND start = 500",
                    "UPDATE sessions SET day_id = 2, start = 500 WHERE group_id = 3 AND line_id = 25",
                    "UPDATE sessions SET day_id = 3, start = 660 WHERE group_id = 3 AND day_id = 2 AND start = 500 AND line_id <> 25")
        self.explains(reasons.locked_together([("Red A", "Due", 500), ("Blue A", "Due", 500)]),
                      reason("relax_teacher", teacher="Teacher 50", n="3 أفواج"))

    def test_one_locked_session_against_a_rule(self):
        self.by_hand()  # Music of Red A is on day 3
        self.change("UPDATE sessions SET locked = 1 WHERE group_id = 1", "UPDATE teachers SET free_day_id = 3 WHERE id = 30")
        self.explains(reasons.locked_together([("Red A", "Tre", 660)]),
                      reason("relax_chosen_day", teacher="Teacher 30", day="Tre"))

    def test_locked_session_in_a_wrong_place(self):
        self.by_hand()
        self.change("UPDATE sessions SET start = 560, locked = 1 WHERE group_id = 1 AND day_id = 2 AND start = 550")
        self.explains(reason("locked", group="Red A", day="Due", start="9:20"))
        self.change("UPDATE sessions SET line_id = 22, start = 550 WHERE locked")
        self.explains(reason("locked", group="Red A", day="Due", start="9:10"))

    def test_max_per_day(self):
        self.count(2, CALC, 7), self.count(2, READ, 3)
        self.explains(reason("relax_max_per_day"))

    def test_two_rules_at_once(self):
        self.change(f"DELETE FROM rules WHERE id = {SAME_DAY}")
        self.count(1, GREEK, 3), self.count(1, CALC, 3)
        self.explains(reason("impossible"))

    def test_group_with_two_mistakes(self):
        self.by_hand()  # 5 locked sessions of a subject that has only 3, and 7 of one that may have 6
        self.change("UPDATE sessions SET locked = 1 WHERE line_id = 22")
        self.count(2, CALC, 7), self.count(2, READ, 3)
        self.explains(reason("impossible_group", group="Blue A"))

    def test_time(self):
        self.explains(reason("time", seconds="0 ثوان", longer="0 ثوان"), seconds=0.0001)
        stopped = solve.Stopped("time", "")
        self.assertIn("60 ثانية", solve.why(stopped, solve.read(self.db), 60, 1, 1)[0].sentence)

    def test_changed(self):
        self.assertEqual(solve.why(solve.Stopped("changed", ""), solve.read(self.db), 1, 1, 1), [reason("changed")])

    def command(self):
        done = subprocess.run([sys.executable, "-m", "ecole.solve", "--threads", "1"], capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 1, done.stderr)
        return [json.loads(line) for line in done.stdout.splitlines()]

    def test_command(self):
        """The quick checks come before the search. Nothing is changed, and no rule is relaxed for real."""
        self.by_hand()
        self.change(f"DELETE FROM rules WHERE id <> {PLACE}")
        self.count(1, GREEK, 3), self.count(1, CALC, 3)
        before = list(self.db.iterdump())
        *_, trying, stopped = self.command()
        self.assertEqual((trying["phase"], stopped["reason"]), ("why", "impossible"))
        self.assertEqual(stopped["reasons"], [reason("relax_free_day", kind="Kind 4")._asdict() | {"groups": []}])
        self.assertEqual(list(self.db.iterdump()), before)
        self.change("UPDATE groups SET room_id = NULL WHERE id = 2")
        [stopped] = self.command()
        self.assertEqual((stopped["reason"], [r["page"] for r in stopped["reasons"]]), ("quick", ["links"]))


class Seed(Case):
    def test_starting_values(self):
        """Before rooms and teachers are given, only that is missing. After, nothing."""
        self.assertEqual({r.page for r in reasons.find(self.db)}, {"links"})
        assign.assign(self.db, save=True)
        self.assertEqual(reasons.find(self.db), [])

    def test_hours_of_year_4(self):
        assign.assign(self.db, save=True)
        with self.db:
            self.db.execute("DELETE FROM blocks WHERE level_id = 4 AND shift_id = 1 AND day_id = 5 AND period = 2")
        [found] = reasons.find(self.db)
        self.assertTrue(found.sentence.startswith("السنة الرابعة: مجموع الحصص 22 سا و30 د، لكن وقت الدوام الواحد 21 سا."))
        self.assertEqual((found.level, found.page), ("stop", "times"))

    def test_one_sport_teacher_for_all(self):
        with self.db:
            self.db.execute("DELETE FROM teachers WHERE id = 26")
        assign.assign(self.db, save=True)
        began = time.monotonic()
        done = subprocess.run([sys.executable, "-m", "ecole.solve"], capture_output=True, encoding="utf-8")
        self.assertLess(time.monotonic() - began, 60)
        [found] = json.loads(done.stdout.splitlines()[-1])["reasons"]
        self.assertTrue(found.pop("groups"))
        self.assertEqual(found | {"groups": ()}, reason(
            "too_much_free_day", teacher="أستاذ(ة) التربية البدنية 1", hours="20 سا و30 د", time="20 سا",
            shifts=" مع أفواج (الدوام الواحد، الدوامين: الفوج الأول)")._asdict())
