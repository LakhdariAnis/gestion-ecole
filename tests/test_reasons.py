import json
import random
import subprocess
import sys
import time
from collections import Counter
from unittest import mock

from ecole import api, assign, db, reasons, solve, wording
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
        words = {"level": "Red", "rule": wording.sentence("not_same_day", "", "Greek", "Latin"), "needed": "4 أيام", "shift": "Early", "days": "3 أيام"}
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
        self.finds(reason("few_places", level="Blue", rule=wording.sentence("part", "first", db.HARD), n=10, shift="Early", most=6))
        self.change(f"UPDATE rules SET mode = 'preferred' WHERE id = {row}")
        self.finds()

    def test_rules_that_say_the_opposite(self):
        """Each pair is one sentence for both levels, and the solver agrees that nothing fits."""
        rule = wording.sentence
        for one, other, words in (
                (("part", CALC, None, "first"), ("part", CALC, None, "second"),
                 (rule("part", "first", "Calc"), rule("part", "second", "Calc"))),
                (("place", LATIN, None, "first"), ("place", LATIN, None, "last"),
                 (rule("place", "first", "Latin"), rule("place", "last", "Latin"))),
                (("next", CALC, LATIN, ""), ("next", READ, LATIN, ""),
                 (rule("next", "", "Calc", "Latin"), rule("next", "", "Read", "Latin"))),
                (("together", MUSIC, LATIN, ""), ("next", LATIN, MUSIC, ""),
                 (rule("together", "", "Music", "Latin"), rule("next", "", "Latin", "Music"))),
                (("together", CALC, LATIN, ""), ("not_same_day", LATIN, CALC, ""),
                 (rule("together", "", "Calc", "Latin"), rule("not_same_day", "", "Latin", "Calc"))),
                (("next", CALC, LATIN, ""), ("not_after", CALC, LATIN, ""),
                 (rule("next", "", "Calc", "Latin"), rule("not_after", "", "Calc", "Latin")))):
            with self.subTest(words):
                self.change("DELETE FROM rules")
                for type, a, b, choice in (one, other):
                    self.add(type, "strict", a, b, choice)
                self.assertIn(reasons.rules_together(words, "Red، Blue"), self.found())
                with self.assertRaises(solve.Stopped):
                    solve.Run(solve.read(self.db), 20).timetable()
                self.change("UPDATE rules SET mode = 'preferred' WHERE id = (SELECT max(id) FROM rules)")
                self.finds()

    def test_a_session_that_fills_a_period_is_at_both_ends(self):
        self.change("DELETE FROM rules", "UPDATE subjects SET max_per_day = 4 WHERE id = 1")
        self.add("place", "strict", CALC, choice="first"), self.add("place", "strict", CALC, choice="last")
        self.finds()

    def test_a_day_without_school(self):
        self.change("DELETE FROM rules")
        self.add("days", "strict", LATIN)  # only day 3
        self.finds()
        self.change("UPDATE rule_days SET day_id = 4")
        words = {"rule": wording.sentence("days", "", "Latin", days=["Festa"]), "shift": "Early"}
        self.finds(*(reason("no_place", level=level, **words) for level in ("Red", "Blue")))

    def test_fewer_lessons_than_exercises(self):
        self.change("DELETE FROM rules")
        self.add("together", "strict", LATIN, GREEK)
        rule = wording.sentence("together", "", "Latin", "Greek")
        self.finds(reason("few_before", level="Red", rule=rule, a="Latin", b="Greek", n=2, most=1))

    def test_sentence_with_days_and_levels(self):
        self.assertEqual(wording.sentence("days", "", "التاريخ", days=["الأحد", "الخميس"], levels=["السنة الأولى"]),
                         "«التاريخ»: كل حصة في أحد هذه الأيام: الأحد، الخميس (السنة الأولى)")
        self.add("days", "strict", LATIN, level=2)
        self.assertEqual([*wording.of_school(self.db).values()][-1], "«Latin»: كل حصة يوم Tre (Blue)")

    def test_too_many_days_to_alternate(self):
        row = self.add("not_next_day", "strict", CALC, READ)
        words = {"level": "Blue", "shift": "Early", "most": "يومان", "needed": "3 أيام",
                 "rule": wording.sentence("not_next_day", "", "Calc", "Read")}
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
        self.explains(reason("relax_free_day", kind="Kind 3"), self.rule("place", "either", "Music"))

    def rule(self, type, choice, a, b=None, who=""):
        return reasons.rules_together([wording.sentence(type, choice, a, b)], who)

    def forced(self):
        """Music of Blue is longer than the others, and fits only into the first block of day 1. No rules yet."""
        self.change("DELETE FROM rules", "UPDATE lines SET minutes = 70 WHERE id = 23", "UPDATE lines SET count = 4 WHERE id = 22",
                    "UPDATE blocks SET end = 570 WHERE level_id = 2 AND shift_id = 1 AND day_id = 1 AND start = 500",
                    "INSERT INTO sets VALUES (7, 'Others')",
                    "INSERT INTO members (set_id, subject_id) VALUES (7, 1), (7, 2), (7, 5)")
        solve.Run(solve.read(self.db), 20).timetable()

    def test_each_type_alone(self):
        """Each rule alone makes the timetable impossible: the search names it, and the quick checks nothing else."""
        self.forced()
        others = {"subject_b": None, "set_b": 7}
        for type, choice, columns, a, b in (
                ("together", "", {"subject_a": CALC, "subject_b": MUSIC}, "Calc", "Music"),
                ("next", "", {"subject_a": CALC, "subject_b": MUSIC}, "Calc", "Music"),
                ("not_same_day", "", {"subject_a": MUSIC, **others}, "Music", "Others"),
                ("not_next_day", "", {"set_a": 7}, "Others", None),
                ("part", "first", {"set_a": 7}, "Others", None),
                ("part", "second", {"subject_a": MUSIC}, "Music", None),
                ("place", "last", {"subject_a": MUSIC}, "Music", None),
                ("not_after", "", {"subject_a": MUSIC, **others}, "Music", "Others"),
                ("days", "", {"subject_a": MUSIC}, "Music", None)):
            with self.subTest(type, choice=choice):
                if choice == "first":
                    self.change("UPDATE blocks SET period = 2 WHERE start = 610")
                with self.db:
                    self.db.execute("DELETE FROM rules")
                    row = {"type": type, "mode": "strict", "choice": choice, "all_levels": 0, **columns}
                    id = self.db.execute(
                        f"INSERT INTO rules ({', '.join(row)}) VALUES ({', '.join('?' * len(row))}) RETURNING id",
                        [*row.values()]).fetchone()[0]
                    self.db.execute("INSERT INTO rule_levels VALUES (?, 2)", [id])
                    if type == "days":
                        self.db.execute("INSERT INTO rule_days VALUES (?, 3)", [id])
                sentence = wording.sentence(type, choice, a, b, ["Tre"] * (type == "days"), ["Blue"])
                self.explains(reasons.rules_together([sentence], "Blue A"))
                for found in reasons.find(self.db):
                    self.assertIn(f"Blue: لا يوجد حل مع القاعدة: {sentence}. ", found.sentence)
                self.change("UPDATE rules SET mode = 'preferred'")
                self.assertEqual(reasons.find(self.db), [])
                solve.Run(solve.read(self.db), 20).timetable()
                if choice == "first":
                    self.change("UPDATE blocks SET period = 1")

    def test_two_rules_that_clash(self):
        """Each one alone is possible. The sentence of the search names both, and only them."""
        self.forced()
        self.add("place", "strict", LATIN, choice="either")  # not the reason
        self.add("not_same_day", "strict", MUSIC, LATIN, level=2)
        solve.Run(solve.read(self.db), 20).timetable()
        row = self.add("next", "strict", MUSIC, LATIN, level=2)
        both = [wording.sentence(type, "", "Music", "Latin", levels=["Blue"]) for type in ("not_same_day", "next")]
        self.explains(reasons.rules_together(both, "Blue A"))
        self.assertEqual(reasons.find(self.db), [reasons.rules_together(both, "Blue")])
        self.change(f"UPDATE rules SET mode = 'preferred' WHERE id = {row}")
        self.assertEqual(reasons.find(self.db), [])
        solve.Run(solve.read(self.db), 20).timetable()

    def test_place(self):
        self.add("next", "strict", CALC, MUSIC), self.add("next", "strict", MUSIC, LATIN)  # in the middle of its day
        said = [wording.sentence("place", "either", "Music"), wording.sentence("next", "", "Calc", "Music"),
                wording.sentence("next", "", "Music", "Latin")]
        self.explains(reasons.rules_together(said, "Red A"))

    def test_hard_sessions(self):
        self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910)", f"DELETE FROM rules WHERE id <> {PLACE}")
        self.hard("strict", 15)  # Latin of Red has one session, always after another one that needs the second period
        self.add("part", "strict", GREEK, choice="second"), self.add("next", "strict", GREEK, LATIN)
        said = [wording.sentence("part", "first", db.HARD), wording.sentence("part", "second", "Greek"),
                wording.sentence("next", "", "Greek", "Latin")]
        self.explains(reasons.rules_together(said, "Red A"))

    def test_same_day(self):
        self.change(f"DELETE FROM rules WHERE id = {NEXT_DAY}")
        self.count(1, LATIN, 2), self.count(1, CALC, 3)
        self.explains(self.rule("not_same_day", "", "Greek", "Latin", "Red A"))

    def test_not_next_day(self):
        self.change(f"DELETE FROM rules WHERE id = {SAME_DAY}", "UPDATE kinds SET free_day = 'off'")
        self.count(1, GREEK, 3), self.count(1, CALC, 3)
        self.explains(self.rule("not_next_day", "", "Greek", "Latin", "Red A"))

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
        """Two types of teachers without a free day: no single rule is enough."""
        self.change(f"DELETE FROM rules WHERE id <> {PLACE}")
        self.count(1, GREEK, 3), self.count(1, LATIN, 3), self.count(1, CALC, 3), self.count(1, READ, 2)
        self.explains(reason("impossible"))

    def test_group_with_two_mistakes(self):
        self.by_hand()  # 5 locked sessions of a subject that has only 3, and 7 of one that may have 6
        self.change("UPDATE sessions SET locked = 1 WHERE line_id = 22")
        self.count(2, CALC, 7), self.count(2, READ, 3)
        self.explains(reason("impossible_group", group="Blue A"))

    def test_time(self):
        self.explains(reason("time", seconds="0 ثوان", longer="0 ثوان"), seconds=0.0001)
        stopped = solve.Stopped("time", "")
        self.assertIn("دقيقة واحدة", solve.why(stopped, solve.read(self.db), 60, 1, 1)[0].sentence)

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


class Order(Tiny):
    """A strict order in the week that is impossible: the sentence has its level, its subject and the boxes that do not fit."""
    explains = Solver.explains

    def setUp(self):
        super().setUp()
        self.four_lines()
        self.change("DELETE FROM rules")

    def said(self, first, last, subject="Calc"):
        return wording.order(subject, "Red", first, last)

    def about(self, set_id, *lines):
        """A set of these lines."""
        self.change(f"INSERT INTO sets VALUES ({set_id}, 'Set {set_id}')",
                    *(f"INSERT INTO members (set_id, line_id) VALUES ({set_id}, {line})" for line in lines))

    def rule(self, type, choice, a, b=None):
        """A strict rule about sets. Returns its sentence."""
        self.change(f"INSERT INTO rules (type, mode, set_a, set_b, choice) VALUES ('{type}', 'strict', {a}, {b or 'NULL'}, '{choice}')")
        if type == "days":
            self.change("INSERT INTO rule_days SELECT id, 3 FROM rules")
        return wording.sentence(type, choice, f"Set {a}", b and f"Set {b}", ["Tre"] * (type == "days"))

    def proves(self, quick, search):
        """The quick checks find just this, and the search says the same. Without the order there is a timetable."""
        self.assertEqual(reasons.find(self.db), [quick])
        self.explains(search)
        for mode in ("preferred", "off"):
            self.change(f"UPDATE orders SET mode = '{mode}'")
            self.assertEqual(reasons.find(self.db), [])
        solve.Run(solve.read(self.db), 20).timetable()

    def alone(self, first, last):
        return reason("relax_order", who="Red A: ", order=self.said(first, last))

    def test_more_on_a_day_than_allowed(self):
        self.order("strict", ["any", "day", "next", "day"], {self.A: 1}, {self.D: 1, self.B: 1}, {self.C: 1}, {self.B: 1}, {self.A: 1})
        self.proves(reason("order_many", order=self.said(2, 5), n="4 حصص", most="3 حصص"), self.alone(2, 5))
        self.assertEqual(self.said(2, 5), "«Calc» في Red: ترتيب الحصص في الأسبوع (الخانات من 2 إلى 5)")

    def test_longer_than_a_day(self):
        self.change("UPDATE subjects SET max_per_day = 6 WHERE id = 1")
        self.order("strict", ["day"] * 4, {self.D: 1}, {self.C: 1}, {self.B: 1}, {self.A: 1}, {self.D: 1})
        self.proves(reason("order_long", order=self.said(1, 5), time="4 سا و10 د", shift="Early", most="3 سا و20 د"), self.alone(1, 5))

    def test_longer_than_a_period(self):
        self.change("UPDATE blocks SET period = 2 WHERE start IN (610, 910)")
        self.order("strict", ["any", "next", "next"], {self.A: 1}, {self.D: 1}, {self.C: 1}, {self.B: 1})
        self.proves(reason("order_period", order=self.said(2, 4), time="2 سا و30 د", shift="Early", most="1 سا و40 د"), self.alone(2, 4))

    def test_more_days_than_there_are(self):
        """Four pairs of the same day, and no two of them fit on one day."""
        self.order("strict", ["day", "any"] * 3 + ["day"], *({line: 1} for line in (self.A, self.B, self.C, self.D) * 2))
        self.proves(reason("order_days", order=self.said(1, 8), shift="Early", days=3, most="3 حصص"), self.alone(1, 8))

    def test_a_box_with_two_sessions_can_begin_and_end_a_day(self):
        self.order("strict", ["day"] * 3, {self.D: 1}, {self.C: 2}, {self.B: 1}, {self.A: 1})
        self.assertEqual(reasons.find(self.db), [])
        solve.Run(solve.read(self.db), 20).timetable()

    def with_rule(self, rule, first, last):
        both = [rule], [self.said(first, last)]
        self.proves(reasons.rules_together(both[0], "Red", both[1]), reasons.rules_together(both[0], "Red A", both[1]))

    def test_directly_after_against_the_place_in_the_period(self):
        self.about(8, self.D)
        self.order("strict", ["any", "next"], {self.B: 1}, {self.C: 1}, {self.D: 2})
        self.with_rule(self.rule("place", "first", 8), 2, 3)

    def test_against_lessons_before_exercises(self):
        self.about(8, self.A), self.about(9, self.B)
        self.order("strict", ["any", "any"], {self.C: 1}, {self.B: 2}, {self.A: 2})
        self.with_rule(self.rule("together", "", 8, 9), 2, 3)

    def test_against_chosen_days(self):
        self.about(8, self.A)
        self.order("strict", ["any", "any"], {self.C: 1}, {self.A: 2}, {self.B: 2})
        self.with_rule(self.rule("days", "", 8), 2, 3)

    def test_quick_checks_against_the_solver(self):
        """What they call impossible is impossible, for any order and rule."""
        dice, seen = random.Random(1), 0
        self.about(8, self.D), self.about(9, self.B)
        for _ in range(150):
            with self.db:
                self.db.execute("DELETE FROM orders")
                self.db.execute("DELETE FROM rule_days")
                self.db.execute("DELETE FROM rules")
                self.db.execute("UPDATE blocks SET period = ? WHERE start IN (610, 910)", [dice.choice((1, 2))])
            type = dice.choice(("place", "together", "days"))
            self.rule(type, dice.choice(("first", "last", "either")) if type == "place" else "", 8, 9 if type == "together" else None)
            cards = [line for line in (self.A, self.B, self.C, self.D) * 2 if dice.random() < 0.9]
            dice.shuffle(cards)
            boxes = []
            while cards:
                boxes.append(Counter(cards.pop() for _ in range(min(len(cards), dice.choice((1, 1, 2, 3))))))
            self.order("strict", dice.choices(("any", "any", "day", "next"), k=len(boxes) - 1), *boxes)
            found = [r.sentence for r in reasons.find(self.db)]
            if found:
                seen += 1
                data = solve.read(self.db)
                self.assertNotEqual(solve.clash(data | {"groups": data["groups"][:1]}, 60, 1)[1], [], found)
        self.assertGreater(seen, 20)

    def test_only_with_a_rule_that_is_not_counted(self):
        self.about(8, self.C, self.D)
        self.order("strict", ["any", "day", "any"], {self.A: 1}, {self.B: 1}, {self.C: 1}, {self.A: 1})
        self.change("INSERT INTO rules (type, mode, subject_a, choice) VALUES ('place', 'strict', 4, 'either')")  # not the reason
        self.about(9, self.B)
        rule = self.rule("not_same_day", "", 8, 9)
        self.assertEqual(reasons.find(self.db), [])
        self.explains(reasons.rules_together([rule], "Red A", [self.said(2, 3)]))

    def test_only_with_the_other_groups(self):
        """Four groups with three sessions of Greek: directly after each other, the teacher has only one group on a day."""
        self.change("UPDATE lines SET count = 3 WHERE id = 14", "UPDATE lines SET count = 1 WHERE id IN (101, 102)",
                    "UPDATE subjects SET max_per_day = 3 WHERE id = 4", "UPDATE levels SET has_timetable = 0 WHERE id = 2",
                    "UPDATE groups SET shift_id = 1")
        for n in (4, 5):
            self.change(f"INSERT INTO rooms (id, name) VALUES ({n}, 'Room {n}')",
                        f"INSERT INTO groups (id, level_id, name, shift_id, room_id) VALUES ({n}, 1, '{n}', 1, {n})",
                        f"INSERT INTO teachers (id, name, kind_id) VALUES ({n}, 'Teacher {n}', 1)",
                        f"INSERT INTO links (group_id, kind_id, teacher_id) VALUES ({n}, 1, {n}), ({n}, 3, 30), ({n}, 4, 40), ({n}, 5, 50)")
        self.change("INSERT INTO rooms (id, name) VALUES (3, 'Room 3')", "UPDATE groups SET room_id = 3 WHERE id = 2")
        self.order("strict", ["next", "next"], {14: 1}, {14: 1}, {14: 1}, subject=GREEK)
        self.assertEqual([r for r in reasons.find(self.db) if r.level == "stop"], [])
        self.explains(reason("relax_teacher", teacher="Teacher 40", n="4 أفواج"),
                      reason("relax_order", who="", order=self.said(1, 3, "Greek")))
        self.change("DELETE FROM orders")
        solve.Run(solve.read(self.db), 20).timetable()

    def test_locked_session(self):
        self.order("strict", ["any", "any"], {self.C: 1}, {self.A: 2}, {self.B: 2})
        self.change("INSERT INTO sessions (group_id, line_id, day_id, start, minutes, locked) VALUES (1, 101, 3, 660, 50, 1), (1, 104, 1, 500, 50, 1)")
        self.explains(reasons.locked_together([("Red A", "Tre", 660)], orders=[self.said(2, 3)]))
        self.change("DELETE FROM orders")
        solve.Run(solve.read(self.db), 20).timetable()

    def test_the_search_for_the_reason_has_its_own_time(self):
        self.order("strict", ["day"] * 3, {self.D: 1}, {self.C: 1}, {self.B: 1}, {self.A: 1})
        data, stopped = solve.read(self.db), solve.Stopped("impossible", "", 1)
        self.assertEqual(solve.why(stopped, data, 0.0001, 1, 1), [self.alone(1, 4)])
        with mock.patch.object(solve, "clash", return_value=([], [])) as clash, mock.patch.object(solve, "relaxations", return_value=[]):
            self.assertEqual(solve.why(stopped, data, 3600, 1, 1), [reason("impossible_group", group="Red A")])
        self.assertLessEqual(clash.call_args.args[1], 60)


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
