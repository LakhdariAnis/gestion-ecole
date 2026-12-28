"""Proves a saved timetable: lists every broken rule. Run: uv run python -m ecole.check

It shares no code with the solver, so a mistake there cannot hide here.
"""
import itertools
import sys
from collections import Counter, defaultdict
from contextlib import closing
from typing import NamedTuple

from ecole import db


class Broken(NamedTuple):
    rule: str
    mode: str  # 'strict' or 'preferred'
    group: str = ""
    teacher: str = ""
    day: str = ""
    start: int | None = None  # minutes from midnight
    detail: str = ""
    row: int | None = None  # id in the table rules; None: another rule
    other: str = ""  # of a row: the name of its other set, or its choice


class Rule(NamedTuple):
    """A row of the table rules, for one level. sprint/rules.md says what each type means."""
    row: int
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


# Rules that the school chooses. All others say that the timetable does not fit the school at all.
SCHOOL_RULES = {"edge", "max_per_day", "same_day", "alternate", "free_day", "free_afternoon", "busy", "morning",
                "together", "next", "not_same_day", "not_next_day", "part", "place", "not_after", "days"}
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
        self.pairs = rows("SELECT * FROM pairs")
        self.links = {(k["group_id"], k["kind_id"]): k["teacher_id"] for k in rows("SELECT * FROM links")}
        self.groups = {g["id"]: g for g in rows("""
            SELECT g.*, l.has_timetable, l.name || ' ' || g.name AS title
            FROM groups g JOIN levels l ON l.id = g.level_id ORDER BY l.pos, g.id""")}
        self.teachers = {t["id"]: t for t in rows("""
            SELECT t.*, k.homeroom, k.free_day, k.free_afternoon, k.no_holes FROM teachers t JOIN kinds k ON k.id = t.kind_id ORDER BY t.id""")}
        self.rooms = rows("SELECT * FROM rooms ORDER BY id")
        mode = con.execute("SELECT value FROM school WHERE key = 'morning'").fetchone()
        self.morning = mode[0] if mode else "preferred"  # only 'strict' is checked: a wish would fill the page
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
        self.rules = self._rules(rows)
        self.study_days = {day for g in self.groups.values() if g["has_timetable"] for day in self.blocks[g["id"]]}

    def _rules(self, rows):
        """{level: its rules}, without those that are off or do nothing there."""
        members, levels, days = defaultdict(list), defaultdict(set), defaultdict(set)
        for m in rows("SELECT * FROM members"):
            members[m["set_id"]].append(m)
        for r in rows("SELECT * FROM rule_levels"):
            levels[r["rule_id"]].add(r["level_id"])
        for r in rows("SELECT * FROM rule_days"):
            days[r["rule_id"]].add(r["day_id"])
        names = {s["id"]: s["name"] for s in rows("SELECT * FROM sets")}
        # A copied row says the same as an old column, which is checked below.
        table = rows("SELECT * FROM rules WHERE mode <> 'off' AND NOT copied ORDER BY id")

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
            # The sessions with a place at an end, by the mode of their rule. Those of subjects.edge have one too.
            ends = {(end, mode): {n["id"] for n in lines if self.subjects[n["subject_id"]]["edge"] == mode}
                    for end in ("first", "last") for mode in ("strict", "preferred")}
            for r in table:
                if not r["all_levels"] and level not in levels[r["id"]]:
                    continue
                (name_a, a), (name_b, b) = side(r, "a", lines), side(r, "b", lines)
                b -= a
                if not a or r["type"] in TWO and not b:
                    continue
                here.append(Rule(r["id"], r["type"], r["mode"], a, b, r["choice"], frozenset(days[r["id"]]),
                                 name_a, name_b, frozenset(), frozenset()))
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
        if subject["edge"] != "off":
            for s in some:
                if not _at_edge(s, mine, blocks.get(day, ())):
                    found.append(Broken("edge", subject["edge"], title, name_of(subject), names[day],
                                        s["start"], subject["name"]))

    if school.morning == "strict":
        for s in mine:
            line = lines[s["line_id"]]
            some = blocks.get(s["day_id"], ())
            period = next((b["period"] for b in some if b["start"] <= s["start"] < b["end"]), None)
            if line["morning"] and period is not None and period != min(b["period"] for b in some):
                subject = subjects[line["subject_id"]]
                found.append(Broken("morning", "strict", title, name_of(subject), names[s["day_id"]], s["start"],
                                    line["label"] or subject["name"]))

    # A pair speaks about a group only when it has both subjects.
    has = {n["subject_id"] for n in lines.values() if n["level_id"] == group["level_id"]}
    alternate = {}
    for pair in school.pairs:
        a, b = pair["subject_a"], pair["subject_b"]
        if not {a, b} <= has:
            continue
        if pair["same_day"] != "off":
            for day in blocks:
                if by_day.get((a, day)) and by_day.get((b, day)):
                    late = max(by_day[a, day][0], by_day[b, day][0], key=lambda s: s["start"])
                    found.append(Broken("same_day", pair["same_day"], title,
                                        name_of(subjects[lines[late["line_id"]]["subject_id"]]), names[day],
                                        late["start"], f"{subjects[a]['name']} + {subjects[b]['name']}"))
        for subject in (a, b):
            if pair["alternate"] != "off" and alternate.get(subject) != "strict":
                alternate[subject] = pair["alternate"]
    for subject, mode in alternate.items():
        for day, following in itertools.pairwise(d for d in school.days if d in blocks):
            if by_day.get((subject, day)) and by_day.get((subject, following)):
                found.append(Broken("alternate", mode, title, name_of(subjects[subject]), names[following],
                                    by_day[subject, following][0]["start"], subjects[subject]["name"]))

    rules = school.rules[group["level_id"]]
    week = _week(school, group, mine) if rules else ()
    for rule in rules:
        for s in TYPES[rule.type](rule, week):
            line = lines[s["line_id"]]
            subject, detail = subjects[line["subject_id"]], line["label"] or subjects[line["subject_id"]]["name"]
            other = rule.choice or (rule.name_b if s["line_id"] in rule.a else rule.name_a)
            if rule.type == "not_same_day":  # these two are about the sets, not about one session
                detail, other = rule.name_a, rule.name_b
            elif rule.type == "not_next_day":
                detail, other = rule.name_a if s["line_id"] in rule.a else rule.name_b, ""
            found.append(Broken(rule.type, rule.mode, title, name_of(subject), names[s["day_id"]], s["start"], detail,
                                rule.row, other))
    return found


def kept(con, found):
    """{id in the table rules: (kept, all)}, of the rules that are not off. found: what check() says."""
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
                else:
                    every[r.row] += sum(lines[n] for n in (r.b if r.type in TWO else r.a))
    return {row: (n - broken[row], n) for row, n in every.items()}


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
        found.append(Broken("free_day", teacher["free_day"], "", teacher["name"], school.names.get(wanted, "")))
    if teacher["free_afternoon"] != "off" and school.afternoon is not None and not free_afternoons(school, work):
        found.append(Broken("free_afternoon", teacher["free_afternoon"], "", teacher["name"]))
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


def _at_edge(session, mine, blocks):
    """Whether no other session of the group is before it, or none after it, in its period."""
    period = next((b["period"] for b in blocks if b["start"] <= session["start"] < b["end"]), None)
    start = min((b["start"] for b in blocks if b["period"] == period), default=0)
    end = max((b["end"] for b in blocks if b["period"] == period), default=0)
    others = [s["start"] for s in mine if s["day_id"] == session["day_id"] and start <= s["start"] < end]
    return bool(others) and session["start"] in (min(others), max(others))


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
        print(f"rule {row}: kept {n} of {every}")
    print(f"{sum(b.mode == 'strict' for b in found)} strict, {sum(b.mode == 'preferred' for b in found)} preferred")
    print(f"{sum(minutes for _, minutes in empty)} minutes of empty time between the sessions of {len(empty)} teachers")
    return any(b.mode == "strict" for b in found)


if __name__ == "__main__":
    sys.exit(main())
