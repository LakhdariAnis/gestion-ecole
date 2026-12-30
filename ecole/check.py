"""Proves a saved timetable: lists every broken rule. Run: uv run python -m ecole.check

It takes no code from the solver, so a mistake there cannot hide here.
"""
import itertools
import sys
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
from typing import NamedTuple

from ecole import db, wording


class Broken(NamedTuple):
    rule: str
    mode: str  # 'strict' or 'preferred'
    group: str = ""
    teacher: str = ""
    day: str = ""
    start: int | None = None  # minutes from midnight
    detail: str = ""
    row: int | tuple | None = None  # id in the table rules, or ("order", id in the table orders); None: another rule
    text: str = ""  # of a row: its sentence in Arabic; of an order: which session has to be where
    kind: int | None = None  # of a rule of a type of teacher: its id


class Rule(NamedTuple):
    """A row of the table rules, for one level, or its order of a subject. sprint/rules.md says what each type means."""
    row: int | tuple
    type: str
    mode: str
    a: frozenset  # ids of lines
    b: frozenset
    choice: str
    days: frozenset
    name_a: str
    name_b: str
    first: frozenset  # 'place': the lines that may stand between a session of A and the beginning of the period
    last: frozenset  # the same for the end
    text: str = ""  # its sentence in Arabic
    boxes: tuple = ()  # 'order': for each box {line: how many of its sessions}
    arrows: tuple = ()  # from each box to the next: 'any', 'day', 'next'


# Rules that the school chooses. All others say that the timetable does not fit the school at all.
SCHOOL_RULES = {"max_per_day", "free_day", "free_afternoon", "busy", "together", "next", "not_same_day", "not_next_day",
                "part", "place", "not_after", "days", "order"}
TWO = {"together", "next", "not_same_day", "not_after"}  # types that do nothing without a session of B


class School:
    """The saved school, read once: the checks run on it without the database, also with sessions in other places."""

    def __init__(self, con):
        def rows(sql):
            return [dict(row) for row in con.execute(sql)]

        self.days = {d["id"]: d["name"] for d in rows("SELECT * FROM days WHERE active ORDER BY pos, id")}
        self.names = {d["id"]: d["name"] for d in rows("SELECT * FROM days")}
        self.subjects = {s["id"]: s for s in rows("SELECT * FROM subjects")}
        self.lines = {n["id"]: n for n in rows("SELECT * FROM lines")}
        self.links = {(k["group_id"], k["kind_id"]): k["teacher_id"] for k in rows("SELECT * FROM links")}
        self.groups = {g["id"]: g for g in rows("""
            SELECT g.*, l.has_timetable, l.name || ' ' || g.name AS title
            FROM groups g JOIN levels l ON l.id = g.level_id ORDER BY l.pos, g.id""")}
        self.teachers = {t["id"]: t for t in rows("""
            SELECT t.*, k.homeroom, k.free_day, k.free_afternoon, k.no_holes FROM teachers t JOIN kinds k ON k.id = t.kind_id ORDER BY t.id""")}
        self.rooms = rows("SELECT * FROM rooms ORDER BY id")
        self.busy = defaultdict(list)  # teacher -> the times when the teacher cannot work
        for b in rows("SELECT * FROM busy ORDER BY id"):
            self.busy[b["teacher_id"]].append(b)
        self.sessions = defaultdict(list)
        for s in rows("SELECT *, start + minutes AS end FROM sessions ORDER BY start, id"):
            self.sessions[s["group_id"]].append(s)
        times = defaultdict(lambda: defaultdict(list))  # (level, shift) -> day -> blocks
        seconds = Counter()  # the starts of the second periods
        for b in rows("SELECT * FROM blocks ORDER BY start"):
            if b["day_id"] in self.days:
                times[b["level_id"], b["shift_id"]][b["day_id"]].append(b)
                seconds[b["start"]] += b["period"] > 1
        # The afternoon begins when most second periods do, so one odd day does not move it. None: there is none.
        self.afternoon = next((start for start, n in seconds.most_common(1) if n), None)
        # Noon: from when the last pupils go to eat until the afternoon begins. Then a teacher eats too.
        noon = [(a["end"], b["start"]) for week in times.values() for day in week.values()
                for a, b in itertools.pairwise(day) if a["period"] < b["period"] and b["start"] == self.afternoon]
        self.noon = max(noon, default=(0, 0))
        self.blocks = {g["id"]: times[g["level_id"], g["shift_id"]] for g in self.groups.values()}
        self.periods = {}  # group -> [(day, [(start, end) of each period])], in the order of the week
        for g in self.groups.values():
            week = self.blocks[g["id"]]
            self.periods[g["id"]] = [(day, [(some[0]["start"], some[-1]["end"]) for some in (
                [b for b in week[day] if b["period"] == n] for n in sorted({b["period"] for b in week[day]}))])
                for day in self.days if day in week]
        self.rules = self._rules(rows, wording.of_school(con))
        for o in wording.of_orders(con):
            if o["mode"] != "off" and o["level_id"] in self.rules:
                self.rules[o["level_id"]].append(Rule(
                    ("order", o["id"]), "order", o["mode"], frozenset().union(*o["boxes"]), frozenset(), "", frozenset(),
                    self.subjects[o["subject_id"]]["name"], "", frozenset(), frozenset(), o["sentence"], o["boxes"], o["arrows"]))
        self.study_days = {day for g in self.groups.values() if g["has_timetable"] for day in self.blocks[g["id"]]}

    def _rules(self, rows, sentences):
        """{level: its rows of the table rules}, without those that are off or do nothing there."""
        members, levels, days = defaultdict(list), defaultdict(set), defaultdict(set)
        for m in rows("SELECT * FROM members"):
            members[m["set_id"]].append(m)
        for r in rows("SELECT * FROM rule_levels"):
            levels[r["rule_id"]].add(r["level_id"])
        for r in rows("SELECT * FROM rule_days"):
            days[r["rule_id"]].add(r["day_id"])
        names = {s["id"]: s["name"] for s in rows("SELECT * FROM sets")}
        table = rows("SELECT * FROM rules WHERE mode <> 'off' ORDER BY id")

        def side(rule, end, lines):
            """The name of A or B, and its lines among these."""
            set_id, subject = rule[f"set_{end}"], rule[f"subject_{end}"]
            some = members[set_id] if set_id else [{"subject_id": subject, "line_id": None}]
            subjects, single = {m["subject_id"] for m in some}, {m["line_id"] for m in some}
            return (names[set_id] if set_id else self.subjects[subject]["name"] if subject else "",
                    frozenset(n["id"] for n in lines if n["subject_id"] in subjects or n["id"] in single))

        found = {}
        for level in {g["level_id"] for g in self.groups.values()}:
            lines, here = [n for n in self.lines.values() if n["level_id"] == level], []
            ends = defaultdict(set)  # (end, mode) -> the sessions with a place at this end, by the mode of their rule
            for r in table:
                if not r["all_levels"] and level not in levels[r["id"]]:
                    continue
                (name_a, a), (name_b, b) = side(r, "a", lines), side(r, "b", lines)
                b -= a
                if not a or r["type"] in TWO and not b:
                    continue
                here.append(Rule(r["id"], r["type"], r["mode"], a, b, r["choice"], frozenset(days[r["id"]]),
                                 name_a, name_b, frozenset(), frozenset(), sentences[r["id"]]))
                for end in ("first", "last") if r["type"] == "place" else ():
                    if r["choice"] in (end, "either"):
                        ends[end, r["mode"]] |= a
            # A strict rule never leans on a preferred one.
            found[level] = [r._replace(**{end: frozenset(ends[end, "strict"] | (ends[end, "preferred"] if r.mode == "preferred" else set()))
                                          for end in ("first", "last")}) if r.type == "place" else r for r in here]
        return found

    def teacher(self, group, session):
        """The id of the teacher of a session, or None."""
        return self.links.get((group["id"], self.subjects[self.lines[session["line_id"]]["subject_id"]]["kind_id"]))


def check(con):
    """Every broken rule of the saved timetable. An empty list means that it is right."""
    found, school = [], School(con)
    in_room, of_teacher = defaultdict(list), defaultdict(list)  # (day, start, end, group)
    for id, group in school.groups.items():
        title, mine = group["title"], school.sessions[id]
        # A group without a timetable is in its room during all its times.
        uses = mine if group["has_timetable"] else [b for day in school.blocks[id].values() for b in day]
        if group["room_id"] is None:
            found.append(Broken("no_room", "strict", title))
        else:
            in_room[group["room_id"]] += [(s["day_id"], s["start"], s["end"], title) for s in uses]
        if not group["has_timetable"]:
            found += [Broken("count", "strict", title, "", school.names[s["day_id"]], s["start"], "0") for s in mine]
            continue
        found += check_group(school, group, mine)
        for teacher, use in uses_of_teachers(school, group, mine):
            of_teacher[teacher].append(use)
    for teacher in school.teachers.values():
        found += check_teacher(school, teacher, of_teacher[teacher["id"]])
    for room in school.rooms:
        found += _twice("room_twice", in_room[room["id"]], school.names, detail=room["name"])
    return found


def uses_of_teachers(school, group, mine):
    """(teacher, (day, start, end, group)) for each session that has a teacher."""
    for s in mine:
        teacher = school.teacher(group, s)
        if teacher is not None:
            yield teacher, (s["day_id"], s["start"], s["end"], group["title"])


def check_group(school, group, mine):
    """The broken rules inside one group. mine: its sessions, in the order of their start."""
    names, subjects, lines, blocks = school.names, school.subjects, school.lines, school.blocks[group["id"]]
    title, found = group["title"], []
    found += _times(title, mine, blocks, school.days, names)
    found += _counts(title, group["level_id"], mine, lines, subjects, names)

    by_day = defaultdict(list)  # (subject, day) -> sessions
    without = set()
    for s in mine:
        subject = subjects[lines[s["line_id"]]["subject_id"]]
        by_day[subject["id"], s["day_id"]].append(s)
        if school.teacher(group, s) is None:
            without.add(subject["name"])
    found += [Broken("no_teacher", "strict", title, detail=name) for name in sorted(without)]

    def name_of(subject):
        teacher = school.links.get((group["id"], subject["kind_id"]))
        return school.teachers[teacher]["name"] if teacher else ""

    for (subject, day), some in by_day.items():
        subject = subjects[subject]
        if len(some) > subject["max_per_day"]:
            found.append(Broken("max_per_day", "strict", title, name_of(subject), names[day],
                                some[subject["max_per_day"]]["start"], subject["name"]))

    rules = school.rules[group["level_id"]]
    week = _week(school, group, mine) if rules else ()
    for rule in rules:
        broken = (_order(school, rule, week) if rule.type == "order" else
                  ((s, rule.text) for s in TYPES[rule.type](rule, week)))
        for s, text in broken:
            line = lines[s["line_id"]]
            subject, detail = subjects[line["subject_id"]], line["label"] or subjects[line["subject_id"]]["name"]
            if rule.type in ("not_same_day", "not_next_day"):  # these two are about the sets, not about one session
                detail = rule.name_a if rule.type == "not_same_day" or s["line_id"] in rule.a else rule.name_b
            found.append(Broken(rule.type, rule.mode, title, name_of(subject), names[s["day_id"]], s["start"], detail,
                                rule.row, text))
    return found


def kept(con, found):
    """{Rule.row: (kept, all)}, of the rules and orders that are not off. found: what check() says."""
    school, broken = School(con), Counter(b.row for b in found)
    every = Counter({r.row: 0 for rules in school.rules.values() for r in rules})
    for id, group in school.groups.items():
        if group["has_timetable"] and school.sessions[id]:
            week = _week(school, group, school.sessions[id])
            lines = Counter(s["line_id"] for day in week for some in day for s in some)
            for r in school.rules[group["level_id"]]:
                if r.type == "not_same_day":
                    every[r.row] += len(week)
                elif r.type == "not_next_day":
                    every[r.row] += (len(week) - 1) * (1 + bool(r.b)) if week else 0
                elif r.type == "order":  # the free sessions do not count
                    every[r.row] += sum(min(lines[n], sum(box.get(n, 0) for box in r.boxes)) for n in r.a)
                else:
                    every[r.row] += sum(lines[n] for n in (r.b if r.type in TWO else r.a))
    return {row: (n - broken[row], n) for row, n in every.items()}


def kept_by_teachers(con, found):
    """The same for the preferred rules about teachers: {("free_day" or "free_afternoon", id of the type of teacher): of its
    teachers, ("busy", None): of the sessions of those who rather do not work at some times}."""
    school, broken = School(con), Counter((b.rule, b.kind) for b in found if b.mode == "preferred")
    work, every = Counter(), Counter()
    for id, group in school.groups.items():
        if group["has_timetable"]:
            work.update(teacher for teacher, _ in uses_of_teachers(school, group, school.sessions[id]))
    for t in work:
        teacher = school.teachers[t]
        for rule in ("free_day", "free_afternoon"):
            every[rule, teacher["kind_id"]] += teacher[rule] == "preferred"
        if any(b["mode"] == "preferred" for b in school.busy.get(t, ())):
            every["busy", None] += work[t]
    return {key: (n - broken[key], n) for key, n in every.items() if n}


def _week(school, group, mine):
    """The sessions of a group: a list for each study day, in it a list for each period."""
    on = defaultdict(list)
    for s in mine:
        on[s["day_id"]].append(s)
    return [[[s for s in on[day] if start <= s["start"] < end] for start, end in periods]
            for day, periods in school.periods[group["id"]]]


# One function for each type of rule. Each gives a session for every time that the rule is broken.

def _together(rule, week):
    for day in week:
        surplus = worst = 0
        for s in itertools.chain(*day):
            surplus += (s["line_id"] in rule.b) - (s["line_id"] in rule.a)
            if surplus > worst:
                worst = surplus
                yield s


def _next(rule, week):
    for some in itertools.chain(*week):
        for before, s in zip([None, *some], some):
            if s["line_id"] in rule.b and (before is None or before["line_id"] not in rule.a):
                yield s


def _not_same_day(rule, week):
    for day in week:
        firsts = [next((s for s in itertools.chain(*day) if s["line_id"] in one), None) for one in (rule.a, rule.b)]
        if all(firsts):
            yield max(firsts, key=lambda s: s["start"])


def _not_next_day(rule, week):
    for one in (rule.a, rule.b):
        firsts = [next((s for s in itertools.chain(*day) if s["line_id"] in one), None) for day in week]
        for before, s in itertools.pairwise(firsts):
            if before and s:
                yield s


def _part(rule, week):
    for day in week:
        for i, some in enumerate(day):
            if (i == 0) != (rule.choice == "first"):
                yield from (s for s in some if s["line_id"] in rule.a)


def _place(rule, week):
    for some in itertools.chain(*week):
        for i, s in enumerate(some):
            if s["line_id"] in rule.a and not (
                    rule.choice != "last" and all(o["line_id"] in rule.first for o in some[:i])
                    or rule.choice != "first" and all(o["line_id"] in rule.last for o in some[i + 1:])):
                yield s


def _not_after(rule, week):
    for some in itertools.chain(*week):
        seen = False
        for s in some:
            if seen and s["line_id"] in rule.b:
                yield s
            seen = seen or s["line_id"] in rule.a


def _on_days(rule, week):
    for s in itertools.chain(*itertools.chain(*week)):
        if s["line_id"] in rule.a and s["day_id"] not in rule.days:
            yield s


TYPES = {"together": _together, "next": _next, "not_same_day": _not_same_day, "not_next_day": _not_next_day,
         "part": _part, "place": _place, "not_after": _not_after, "days": _on_days}


def _in_order(rule, week):
    """The sessions that the order speaks about: (session, day, period, number in the period)."""
    return [(s, d, (d, p), i) for d, day in enumerate(week) for p, some in enumerate(day) for i, s in enumerate(some)
            if s["line_id"] in rule.a]


def out_of_order(rule, week):
    """How many sessions are not in their place, in a week where none is missing."""
    placed = _best_order(rule, _in_order(rule, week))
    return sum(sum(box.values()) for box in rule.boxes) - sum(before is None for *_, before in placed)


def _order(school, rule, week):
    """The order in the week. (session, why) for each session that is not in its place."""
    flat = _in_order(rule, week)
    placed = _best_order(rule, flat)
    found = [(n, (rule.arrows[box - 1], n, before)) for n, box, before in placed if before is not None]
    for line in rule.a:
        mine = [n for n, (s, *_) in enumerate(flat) if s["line_id"] == line]
        out = [n for n in mine if n not in {n for n, *_ in placed}]
        # Without a session too few, the others are free. The earlier one is right, so the last ones are not.
        free = max(0, len(mine) - sum(box.get(line, 0) for box in rule.boxes))
        found += [(n, _why_out(rule, flat, placed, n)) for n in out[free:]]

    def name(n):
        line = school.lines[flat[n][0]["line_id"]]
        return line["label"] or school.subjects[line["subject_id"]]["name"]

    def text(why, n, other):
        s = flat[other][0]
        return wording.OUT_OF_ORDER[why].format(
            name=name(n), other=name(other), time=f"يوم {school.names[s['day_id']]} على {s['start'] // 60}:{s['start'] % 60:02}")

    return [(flat[n][0], text(*why) if why else rule.text) for n, why in sorted(found, key=lambda one: one[0])]


def _holds(arrow, flat, before, after):
    """Whether the arrow holds from the last session of a box to the first one of the next."""
    (_, day, period, i), (_, day2, period2, i2) = flat[before], flat[after]
    return arrow == "any" or arrow == "day" and day == day2 or arrow == "next" and period == period2 and i2 == i + 1


def _best_order(rule, flat):
    """The week cut into the boxes so that the most sessions are in their place: (session, box, None) for each of them.
    In the place of None, when the arrow to this session does not hold: the session that it comes from."""
    boxes, arrows = rule.boxes, ("any", *rule.arrows, "any")  # arrows[k]: from the box before k to k

    @lru_cache(None)
    def best(n, box, used, before, last):
        """From session n on: (how many are right, the sessions in the boxes). used: the lines of those that this box has.
        before, last: the last session of the box before and of this one, None also when no arrow asks for it."""
        if n == len(flat):
            return 0, ()
        ways, line = [], flat[n][0]["line_id"]
        if used.count(line) < boxes[box].get(line, 0):
            wrong = None if used or before is None or _holds(arrows[box], flat, before, n) else before
            right, rest = best(n + 1, box, tuple(sorted(used + (line,))), None, n if arrows[box + 1] != "any" else None)
            ways.append((right + (wrong is None), ((n, box, wrong),) + rest))
        if box < len(boxes) - 1:
            ways.append(best(n, box + 1, (), last, None))
        ways.append(best(n + 1, box, used, before, last))
        return max(ways, key=lambda way: way[0])  # of equal ones the first: the earlier session is right

    return best(0, 0, (), None, None)[1]


def _why_out(rule, flat, placed, n):
    """Why this session is in no box: (key of wording.OUT_OF_ORDER, session, other session), or None."""
    line = flat[n][0]["line_id"]
    mine = [k for k, box in enumerate(rule.boxes) if box.get(line, 0) > sum(
        b == k and flat[m][0]["line_id"] == line for m, b, _ in placed)]
    for k in mine:
        later, earlier = [m for m, b, _ in placed if b < k and m > n], [m for m, b, _ in placed if b > k and m < n]
        if later:
            return "after", n, later[-1]
        if earlier:
            return "before", n, earlier[0]
    for k in mine:  # it would only make an arrow wrong
        before, after = [m for m, b, _ in placed if b == k - 1], [m for m, b, _ in placed if b == k + 1]
        if before and not _holds(rule.arrows[k - 1], flat, before[-1], n):
            return rule.arrows[k - 1], n, before[-1]
        if after and not _holds(rule.arrows[k], flat, n, after[0]):
            return rule.arrows[k], after[0], n
    return None


def check_teacher(school, teacher, work):
    """The broken rules of one teacher. work: the uses of the teacher in all groups."""
    found = list(_twice("teacher_twice", work, school.names, teacher=teacher["name"]))
    if not work:
        return found
    times = school.busy.get(teacher["id"])
    for day, start, end, group in work if times else ():
        modes = {b["mode"] for b in times if b["day_id"] == day and b["start"] < end and start < b["end"]}
        if modes:  # once for each session, also when it overlaps two times
            found.append(Broken("busy", "strict" if "strict" in modes else "preferred", group, teacher["name"],
                                school.names[day], start))
    busy = {day for day, *_ in work}
    wanted = teacher["free_day_id"]
    if teacher["free_day"] != "off" and (wanted in busy or wanted is None and school.study_days <= busy):
        found.append(Broken("free_day", teacher["free_day"], "", teacher["name"], school.names.get(wanted, ""), kind=teacher["kind_id"]))
    if teacher["free_afternoon"] != "off" and school.afternoon is not None and not free_afternoons(school, work):
        found.append(Broken("free_afternoon", teacher["free_afternoon"], "", teacher["name"], kind=teacher["kind_id"]))
    return found


def free_afternoons(school, work):
    """The study days on which a teacher has nothing that ends after the beginning of the afternoon."""
    late = {day for day, _, end, _ in work if end > school.afternoon}
    return [day for day in school.days if day in school.study_days - late]


def empty_minutes(work, noon):
    """The time of a week in which a teacher waits: between the first and the last session of each day, without the noon."""
    found, until = 0, {}  # day -> the end of the sessions so far
    for day, start, end, _ in sorted(work, key=lambda use: use[:3]):
        since = until.get(day, start)
        if since < start:
            found += start - since - max(0, min(start, noon[1]) - max(since, noon[0]))
        until[day] = max(end, until.get(day, end))
    return found


def longest_day(work):
    """The minutes of work on the day with the most."""
    minutes = Counter()
    for day, start, end, _ in work:
        minutes[day] += end - start
    return max(minutes.values(), default=0)


def empty_time(con):
    """[(name, minutes)] of the teachers for whom the school wants no empty time, the longest first.
    Not a broken rule: some always stays, because of the breaks."""
    school, work = School(con), defaultdict(list)
    for id, group in school.groups.items():
        if group["has_timetable"]:
            for teacher, use in uses_of_teachers(school, group, school.sessions[id]):
                work[teacher].append(use)
    found = [(t["name"], empty_minutes(work[t["id"]], school.noon)) for t in school.teachers.values()
             if t["no_holes"] != "off" and work[t["id"]]]
    return sorted(found, key=lambda one: -one[1])


def _times(title, mine, blocks, days, names):
    """No empty time, no two sessions at once, nothing outside the study times."""
    for day in dict.fromkeys([*days, *(s["day_id"] for s in mine)]):
        some = [s for s in mine if s["day_id"] == day]
        for s in some:
            if not any(b["start"] <= s["start"] and s["end"] <= b["end"] for b in blocks.get(day, ())):
                yield Broken("outside", "strict", title, "", names[day], s["start"])
        for b in blocks.get(day, ()):
            free_from = b["start"]
            for s in some:
                if s["start"] >= b["end"] or s["end"] <= b["start"]:
                    continue
                if s["start"] > free_from:
                    yield Broken("empty", "strict", title, "", names[day], free_from)
                free_from = max(free_from, s["end"])
            if free_from < b["end"]:
                yield Broken("empty", "strict", title, "", names[day], free_from)
    yield from _twice("group_twice", [(s["day_id"], s["start"], s["end"], title) for s in mine], names)


def _counts(title, level, mine, lines, subjects, names):
    """Each line of the level as often and as long as it says, and nothing else."""
    count = Counter(s["line_id"] for s in mine)
    for n in lines.values():
        wanted = n["count"] if n["level_id"] == level else 0
        if count[n["id"]] != wanted:
            yield Broken("count", "strict", title,
                         detail=f"{n['label'] or subjects[n['subject_id']]['name']}: {count[n['id']]} / {wanted}")
    for s in mine:
        wanted = lines[s["line_id"]]["minutes"]
        if s["minutes"] != wanted:
            yield Broken("length", "strict", title, "", names[s["day_id"]], s["start"], f"{s['minutes']} / {wanted}")


def _twice(rule, uses, names, teacher="", detail=""):
    """Two uses of one thing at the same time. A use is (day, start, end, group)."""
    for (day, start, end, group), (day2, start2, end2, group2) in itertools.combinations(sorted(uses, key=lambda u: u[:3]), 2):
        if day == day2 and start2 < end:
            both = group if group == group2 else f"{group} + {group2}"
            yield Broken(rule, "strict", both, teacher, names[day], start2, detail)


def main():
    with closing(db.connect()) as con:
        found, empty = check(con), empty_time(con)
        counts = kept(con, found)
    sys.stdout.reconfigure(encoding="utf-8")
    for b in found:
        time = "" if b.start is None else f"{b.start // 60}:{b.start % 60:02}"
        print(" | ".join([b.mode, b.rule, b.group, b.teacher, b.day, time, b.detail]))
    for row, (n, every) in counts.items():
        print(f"{'order' if isinstance(row, tuple) else 'rule'} {row[1] if isinstance(row, tuple) else row}: kept {n} of {every}")
    print(f"{sum(b.mode == 'strict' for b in found)} strict, {sum(b.mode == 'preferred' for b in found)} preferred")
    print(f"{sum(minutes for _, minutes in empty)} minutes of empty time between the sessions of {len(empty)} teachers")
    return any(b.mode == "strict" for b in found)


if __name__ == "__main__":
    sys.exit(main())
