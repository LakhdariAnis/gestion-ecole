"""Makes the timetable of all groups and saves it. Run: uv run python -m ecole.solve

1. The sessions of shared teachers, and those of every subject with a rule, are placed for all groups together.
   Every group also gets nameless pieces as long as its other sessions, so that each gap can really be filled.
2. For each group alone, its other sessions go into the gaps. A group that cannot be filled forbids its
   arrangement, and step 1 runs again.
With an old timetable, both steps move as few of its sessions as possible.
The first full timetable comes from this, soon. Then step 1 goes on and looks for better ones: preferred rules kept,
and for each teacher days of about the same length, little empty time and a pause at noon. Step 2 fills the newest of them meanwhile.
One model for everything was tried first and is about 15 times slower (spike/feasibility.py).

Only this process may import ortools: it is big and slow to load.
"""
import argparse
import itertools
import json
import math
import os
import queue
import signal
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from typing import NamedTuple

from ortools.sat.python import cp_model

from ecole import api, db, reasons
from ecole.check import TWO, TYPES, Rule
from ecole.generate import Stopped, moved, read, save

FOUND = (cp_model.OPTIMAL, cp_model.FEASIBLE)
# How bad it is, in steps of empty time (15 minutes in the starting values):
RULE = 200  # a preferred rule that is not kept
LONGEST = 6  # one step more on the longest day of a teacher: the hours are spread over the days
NO_PAUSE = 2  # one step of work at noon, for a teacher who also works before and after it


class Item(NamedTuple):
    key: object  # id of the line, of one of several equal lines (Group.names), or ('piece', minutes, strict)
    subject: dict | None  # None for a piece
    minutes: int
    count: int
    strict: tuple = ()  # places in Group.rules: the strict rules that have it in A


class Block(NamedTuple):
    day: int
    period: int
    start: int
    end: int


@dataclass
class Group:
    id: int
    title: str
    blocks: list  # in the order of the week
    first: list  # items placed in step 1. Equal lines are one item, else the search tries all their orders
    names: dict  # line -> key of its item in first
    rest: list  # items placed in step 2, all of one teacher
    rest_teacher: int | None
    teachers: dict  # subject -> teacher
    rules: list  # those of its level, as in check.py
    locked: list

    def teacher(self, item):
        """The teacher of an item of this group. A piece stands for the teacher of one group."""
        return self.teachers[item.subject["id"]] if item.subject else self.rest_teacher

    def periods(self):
        """{day: {number of the period: (start, end)}}, in the order of the week."""
        found = {}
        for b in self.blocks:
            day = found.setdefault(b.day, {})
            day[b.period] = day.get(b.period, (b.start,))[0], b.end
        return {day: dict(sorted(some.items())) for day, some in found.items()}


class School:
    def __init__(self, data):
        self.kinds = {k["id"]: k for k in data["kinds"]}
        self.teachers = {t["id"]: t for t in data["teachers"]}
        self.subjects = {s["id"]: s for s in data["subjects"]}
        self.days = [d["id"] for d in sorted(data["days"], key=lambda d: (d["pos"], d["id"])) if d["active"]]
        levels = {v["id"]: v for v in data["levels"]}
        links = {(k["group_id"], k["kind_id"]): k["teacher_id"] for k in data["links"]}
        lines = {n["id"]: n for n in data["lines"]}
        self.lines = lines
        self.morning = data["morning"]
        self.busy = defaultdict(list)  # teacher -> (day, start, end, mode)
        for b in data["busy"]:
            self.busy[b["teacher_id"]].append((b["day_id"], b["start"], b["end"], b["mode"]))
        rules = {level: self._rules(data, level) for level in levels}
        self.groups, missing = [], defaultdict(list)
        for g in data["groups"]:
            level = levels[g["level_id"]]
            title = f"{level['name']} {g['name']}"
            locked = [s for s in data["locked"] if s["group_id"] == g["id"]]
            for s in locked:
                line = lines[s["line_id"]]
                if not level["has_timetable"] or line["level_id"] != level["id"] or line["minutes"] != s["minutes"]:
                    raise Stopped("locked", f"{title}: a locked session is not in the hours of the level any more",
                                  g["id"], (s["day_id"], s["start"]))
            if not level["has_timetable"]:
                continue
            mine = [n for n in lines.values() if n["level_id"] == level["id"]]
            has = {n["subject_id"] for n in mine}
            kinds = {self.subjects[s]["kind_id"] for s in has}
            for k in sorted(kinds):
                if (g["id"], k) not in links:
                    missing[self.kinds[k]["name"]].append(title)
            # Subjects with a rule are placed in step 1 whoever teaches them: step 2 only fills gaps. Not for a strict
            # part of the day: a nameless piece can keep it too, and names for all hard sessions take much longer.
            home = min((k for k in kinds if self.kinds[k]["homeroom"]), default=None)
            ruled = {lines[n]["subject_id"] for r in rules[level["id"]] if (r.type, r.mode) != ("part", "strict")
                     for n in r.a | r.b}
            fixed = Counter(s["line_id"] for s in locked)
            strict = {n["id"]: tuple(i for i, r in enumerate(rules[level["id"]]) if r.mode == "strict" and n["id"] in r.a)
                      for n in mine}
            alike, rest = defaultdict(list), []
            for n in mine:
                subject = self.subjects[n["subject_id"]]
                if subject["kind_id"] == home and subject["id"] not in ruled:
                    rest.append(Item(n["id"], subject, n["minutes"], n["count"], strict[n["id"]]))
                    continue
                same = [(n["id"] in r.a, n["id"] in r.b) for r in rules[level["id"]]]
                too_many = n["id"] if fixed[n["id"]] > n["count"] else None  # its own item, which then does not fit
                alike[subject["id"], n["minutes"], too_many, *same].append(n)
            first = [Item(some[0]["id"], self.subjects[some[0]["subject_id"]], some[0]["minutes"], sum(n["count"] for n in some),
                          strict[some[0]["id"]]) for some in alike.values()]
            blocks = [Block(b["day_id"], b["period"], b["start"], b["end"]) for b in data["blocks"]
                      if (b["level_id"], b["shift_id"]) == (g["level_id"], g["shift_id"]) and b["day_id"] in self.days]
            self.groups.append(Group(
                g["id"], title, sorted(blocks, key=lambda b: (self.days.index(b.day), b.start)),
                first, {n["id"]: some[0]["id"] for some in alike.values() for n in some}, rest, links.get((g["id"], home)),
                {s: links.get((g["id"], self.subjects[s]["kind_id"])) for s in has}, rules[level["id"]], locked))
        if missing:
            raise Stopped("links", "Groups without a teacher. " + ". ".join(
                f"{kind}: {', '.join(titles)}" for kind, titles in missing.items()))
        if not self.groups:
            raise Stopped("nothing", "No group needs a timetable")
        for g in self.groups:  # proving this by search takes minutes
            hours, times = sum(i.minutes * i.count for i in g.first + g.rest), sum(b.end - b.start for b in g.blocks)
            if hours != times:
                raise Stopped("hours", f"{g.title}: {hours} minutes of sessions, but {times} minutes of study time")
        self.step = math.gcd(*(t for g in self.groups for b in g.blocks for t in (b.start, b.end)),
                             *(i.minutes for g in self.groups for i in g.first + g.rest),
                             *(s["start"] for g in self.groups for s in g.locked))
        # The afternoon begins when most second periods do, the earliest if there are several.
        seconds = [b["start"] for b in data["blocks"] if b["period"] > 1 and b["day_id"] in self.days]
        self.afternoon = max(sorted(set(seconds)), key=seconds.count, default=None)
        self.study_days = [d for d in self.days if any(b.day == d for g in self.groups for b in g.blocks)]
        # Noon: from when the last pupils go to eat until the afternoon begins. Empty when there is no such pause.
        ends = {(b["level_id"], b["shift_id"], b["day_id"], b["period"]): b["end"]
                for b in sorted(data["blocks"], key=lambda b: b["end"])}
        before = [ends.get((b["level_id"], b["shift_id"], b["day_id"], b["period"] - 1), 0) for b in data["blocks"]
                  if b["period"] > 1 and b["day_id"] in self.days and b["start"] == self.afternoon]
        self.noon = range(max(before), self.afternoon, self.step) if any(before) else range(0)

    def _rules(self, data, level):
        """The rules of a level that do something there: the rows of the table, and the old columns as such rows."""
        lines = [n for n in self.lines.values() if n["level_id"] == level]
        none, found = frozenset(), []

        def add(type, mode, a, b=none, choice="", days=none):
            b -= a  # a session in both sets is only in A
            if mode != "off" and a and (b or type not in TWO):
                found.append(Rule(None, type, mode, a, b, choice, days, "", "", none, none))

        def of(subject):
            return frozenset(n["id"] for n in lines if n["subject_id"] == subject)

        def side(rule, end):
            if not rule[f"set_{end}"]:
                return of(rule[f"subject_{end}"])
            some = [m for m in data["members"] if m["set_id"] == rule[f"set_{end}"]]
            subjects, single = {m["subject_id"] for m in some}, {m["line_id"] for m in some}
            return frozenset(n["id"] for n in lines if n["subject_id"] in subjects or n["id"] in single)

        for r in data["rules"]:
            if not r["copied"] and (r["all_levels"] or {"rule_id": r["id"], "level_id": level} in data["rule_levels"]):
                add(r["type"], r["mode"], side(r, "a"), side(r, "b"), r["choice"],
                    frozenset(d["day_id"] for d in data["rule_days"] if d["rule_id"] == r["id"]))
        # Which sessions may stand between a session of the rule and the end. A strict rule never leans on a preferred one.
        ends = defaultdict(set)
        for type, mode, a, choice in [(r.type, r.mode, r.a, r.choice) for r in found] + [
                ("place", s["edge"], of(s["id"]), "either") for s in data["subjects"]]:
            for end in ("first", "last") if type == "place" else ():
                if choice in (end, "either"):
                    ends[end, mode] |= a
        found = [r._replace(**{end: frozenset(ends[end, "strict"] | (ends[end, "preferred"] if r.mode == "preferred" else none))
                               for end in ("first", "last")}) if r.type == "place" else r for r in found]

        # The old columns, until step 405. The checker lets nothing stand between the end and a session of subjects.edge.
        for s in data["subjects"]:
            add("place", s["edge"], of(s["id"]), choice="either")
        alternate = {}
        for p in data["pairs"]:
            a, b = p["subject_a"], p["subject_b"]
            add("not_same_day", p["same_day"], of(a), of(b))
            for subject in (a, b) if of(a) and of(b) else ():
                if p["alternate"] != "off" and alternate.get(subject) != "strict":
                    alternate[subject] = p["alternate"]
        for subject, mode in alternate.items():
            add("not_next_day", mode, of(subject))
        if self.morning == "strict":  # 'preferred' is a small wish of step 2, which the checker does not count
            add("part", "strict", frozenset(n["id"] for n in lines if n["morning"]), choice="first")
        return found

    def busy_mode(self, teacher, day, start, end):
        """'strict', 'preferred' or None: the times of this teacher that a session then overlaps."""
        modes = {mode for d, a, b, mode in self.busy.get(teacher, ()) if d == day and a < end and start < b}
        return "strict" if "strict" in modes else "preferred" if modes else None

    def shut(self, group):
        """For place(): whether the teacher of an item cannot work then, or a strict rule forbids this place by itself."""
        periods = group.periods()

        def against(rule, day, start, end):
            if rule.type == "days":
                return day not in rule.days
            number, (begin, stop) = next((n, p) for n, p in periods[day].items() if p[0] <= start < p[1])
            if rule.type == "part":
                return (number == min(periods[day])) != (rule.choice == "first")
            return rule.type == "place" and not (rule.choice != "last" and (start == begin or rule.first)
                                                 or rule.choice != "first" and (end == stop or rule.last))

        return lambda item, day, start, end: (
            any(against(group.rules[i], day, start, end) for i in item.strict)
            or self.busy_mode(group.teacher(item), day, start, end) == "strict")


def place(m, blocks, items, step, shut):
    """Fill the blocks with the items: no empty time, right counts, not too many of a subject on a day.
    shut(item, day, start, end): a place that is not possible.

    Returns {(key, day, start): variable}."""
    x, of_item, cover, by_day = {}, defaultdict(list), defaultdict(list), defaultdict(list)
    lengths = {i.minutes for i in items}
    for b in blocks:
        # Only times that sessions side by side can reach from both ends of the block.
        after, before = {b.start}, {b.end}
        for t in range(b.start, b.end, step):
            if t in after:
                after |= {t + n for n in lengths}
        for t in range(b.end, b.start, -step):
            if t in before:
                before |= {t - n for n in lengths}
        for item in items:
            for start in range(b.start, b.end - item.minutes + 1, step):
                end = start + item.minutes
                if start not in after or end not in before:
                    continue
                if shut(item, b.day, start, end):
                    continue
                v = x[item.key, b.day, start] = m.new_bool_var("")
                of_item[item.key].append(v)
                if item.subject:
                    by_day[item.subject["id"], item.subject["max_per_day"], b.day].append(v)
                for t in range(start, end, step):
                    cover[b.day, t].append(v)
    for item in items:
        m.add(cp_model.LinearExpr.sum(of_item[item.key]) == item.count)
    for (_, most, _), some in by_day.items():
        if len(some) > most:
            m.add(sum(some) <= most)
    for b in blocks:
        for t in range(b.start, b.end, step):
            m.add_exactly_one(cover[b.day, t])
    return x


def keep_rules(m, school, group, x, cost):
    """The rules of a group, for its sessions in x. Adds to cost what is 1, or more, when a preferred rule is broken.
    What a strict rule forbids for one place alone is not in x: see School.shut()."""
    minutes, total = {i.key: i.minutes for i in group.first}, cp_model.LinearExpr.sum
    periods = group.periods()
    by_day, by_period = defaultdict(list), defaultdict(list)  # -> [(line, start, end, variable)]
    for (key, day, start), v in x.items():
        if key in minutes:
            by_day[day].append((key, start, start + minutes[key], v))
            number = next(n for n, (a, b) in periods[day].items() if a <= start < b)
            by_period[day, number].append((key, start, start + minutes[key], v))

    def need(rule, v, good):
        """v is only right when one of the others is true."""
        if rule.mode == "strict":
            m.add(total(good) >= v)
        elif good:
            broken = m.new_bool_var("")
            m.add(total([broken, *good]) >= v)
            cost.append(broken)
        else:
            cost.append(v)

    def not_both(rule, p, q):
        if rule.mode == "strict":
            m.add(total([p, q]) <= 1)
        else:
            broken = m.new_bool_var("")
            m.add(broken >= total([p, q]) - 1)
            cost.append(broken)

    def some_of(variables):
        on = m.new_bool_var("")
        for v in variables:
            m.add_implication(v, on)
        return on

    seen = {}

    def present(lines, day):
        """1 when a session of these lines is on this day."""
        if (lines, day) not in seen:
            some = [v for key, _, _, v in by_day[day] if key in lines]
            of = {school.lines[n]["subject_id"] for n in lines}
            one = len(of) == 1 and school.subjects[min(of)]["max_per_day"] == 1
            seen[lines, day] = total(some) if one or not some else some_of(some)
        return seen[lines, day]

    chains = {}

    def chain(at, lines, side):
        """{time: 1 only when all sessions between this end of the period and this time are of these lines}"""
        if (at, lines, side) not in chains:
            cover = defaultdict(list)
            for key, start, end, v in by_period[at]:
                for t in range(start, end, school.step) if key in lines else ():
                    cover[t].append(v)
            times = [t for b in group.blocks if (b.day, b.period) == at for t in range(b.start, b.end, school.step)]
            now, found = 1, {}
            for t in times if side == "first" else reversed(times):
                found[t if side == "first" else t + school.step] = now
                if now is not None and cover[t]:
                    then = m.new_bool_var("")
                    m.add(then <= now)
                    m.add(then <= total(cover[t]))
                    now = then
                else:
                    now = None  # never
            chains[at, lines, side] = found
        return chains[at, lines, side]

    for r in group.rules:
        if r.type == "together":
            for some in by_day.values():
                starts = sorted({start for key, start, _, _ in some if key in r.b})
                surplus = 0
                if starts and r.mode == "preferred":
                    surplus = m.new_int_var(0, len(some), "")
                    cost.append(surplus)
                for t in starts:
                    m.add(total([v for key, start, _, v in some if key in r.b and start <= t])
                          <= total([v for key, start, _, v in some if key in r.a and start <= t]) + surplus)
        elif r.type == "next":
            for (day, _), some in by_period.items():
                of = [b for b in group.blocks if b.day == day]
                before = {b.start: a.end for a, b in itertools.pairwise(of)}  # over a break
                for key, start, _, v in some:
                    if key in r.b:
                        until = before.get(start, start)
                        need(r, v, [w for other, _, end, w in some if other in r.a and end == until])
        elif r.type == "not_same_day":
            for day in periods:
                not_both(r, present(r.a, day), present(r.b, day))
        elif r.type == "not_next_day":
            for lines in filter(None, (r.a, r.b)):
                for day, following in itertools.pairwise(periods):
                    not_both(r, present(lines, day), present(lines, following))
        elif r.type == "part":
            for (day, number), some in by_period.items():
                if (number == min(periods[day])) != (r.choice == "first"):
                    for v in [v for key, _, _, v in some if key in r.a]:
                        need(r, v, [])
        elif r.type == "place":
            for at, some in by_period.items():
                for key, start, end, v in some:
                    if key in r.a:
                        good = [chain(at, r.first, "first")[start]] if r.choice != "last" else []
                        good += [chain(at, r.last, "last")[end]] if r.choice != "first" else []
                        if not any(isinstance(g, int) for g in good):  # else it is at the end by itself
                            need(r, v, [g for g in good if g is not None])
        elif r.type == "not_after":
            for some in by_period.values():
                begun, until = None, -1  # begun: 1 when a session of A has begun before this time
                for t in sorted({start for key, start, _, _ in some if key in r.b}):
                    new = [v for key, start, _, v in some if key in r.a and until <= start < t]
                    if new:
                        begun = some_of(new + ([begun] if begun is not None else []))
                    until = t
                    if begun is not None:
                        not_both(r, begun, total([v for key, start, _, v in some if key in r.b and start == t]))
        elif r.type == "days":
            for day, some in by_day.items():
                if day not in r.days:
                    for v in [v for key, _, _, v in some if key in r.a]:
                        need(r, v, [])


def keep(m, group, x, key_of, locks=None):
    """Locked sessions stay where they are. locks: collects {index of the variable: session} instead, for blame()."""
    at = Counter((key_of(s), s["day_id"], s["start"]) for s in group.locked)
    for s in group.locked:
        key, day, start = key_of(s), s["day_id"], s["start"]
        if (key, day, start) not in x or at[key, day, start] > 1:
            raise Stopped("locked", f"{group.title}: a locked session at {start // 60}:{start % 60:02} "
                                    "is outside the study times, breaks a rule or leaves a hole", group.id, (day, start))
        if locks is None:
            m.add(x[key, day, start] == 1)
        else:
            locks[x[key, day, start].index] = s


def _old_places(school, group, old, x, key_of):
    """The keys in x of the old sessions of a group that can stay."""
    found = set()
    for of, line, day, start, minutes in old:
        if of == group.id and line in school.lines and school.lines[line]["minutes"] == minutes:
            found.add((key_of(school.lines[line]), day, start))
    return found & x.keys()


def give_lines(school, group, placed, old):
    """[(line, day, start)] for the places of the items of step 1. A locked session keeps its line, an old one if it can,
    and the others get rather not the same line twice on a day."""
    left = {n: school.lines[n]["count"] for n in group.names}
    before = [(s["line_id"], s["day_id"], s["start"]) for s in group.locked]
    before += [(line, day, start) for of, line, day, start, minutes in old
               if of == group.id and line in school.lines and school.lines[line]["minutes"] == minutes]
    found, open_places, days = [], sorted(placed, key=lambda at: at[1:]), defaultdict(set)

    def give(line, at):
        left[line] -= 1
        days[line].add(at[1])
        open_places.remove(at)
        found.append((line, *at[1:]))

    for line, day, start in before:
        at = group.names.get(line), day, start
        if at in open_places and left[line]:
            give(line, at)
    for at in list(open_places):
        give(max((n for n in left if group.names[n] == at[0] and left[n]),
                 key=lambda n: (at[1] not in days[n], left[n], -n)), at)
    return found


class Shared:
    """Step 1: one model for the sessions of shared teachers and of the subjects with rules, for all groups."""

    def __init__(self, school, locks=None, old=()):
        self.m = m = cp_model.CpModel()
        self.cost = []  # one variable for each preferred rule that is not kept
        self.moved = []  # one for each old session that can stay: whether it does not
        self.x = {}  # group -> its variables, without the pieces
        self.all = {}  # the same with the pieces
        self.busy = busy = defaultdict(list)  # (teacher, day, time) -> the variables of the sessions then
        works = defaultdict(list)
        groups_of = defaultdict(set)
        for g in school.groups:
            pieces = Counter()
            for i in g.rest:
                pieces[i.minutes, i.strict] += i.count
            items = g.first + [Item(("piece", *of), None, of[0], n, of[1]) for of, n in pieces.items()]
            piece = {i.key: ("piece", i.minutes, i.strict) for i in g.rest}
            x = place(m, g.blocks, items, school.step, school.shut(g))
            self.all[g.id] = x
            in_first = {i.key: i for i in g.first}
            keep(m, g, x, lambda s: g.names.get(s["line_id"]) or piece[s["line_id"]], locks)
            if old:
                stay = _old_places(school, g, old, x, lambda line: g.names.get(line["id"]) or piece.get(line["id"]))
                self.moved += [~x[at] for at in stay]
                for at, v in x.items() if stay else ():
                    m.add_hint(v, at in stay)
            self.x[g.id] = {at: v for at, v in x.items() if at[0] in in_first}

            for (key, day, start), v in x.items():
                item = in_first.get(key)
                teacher = g.teachers[item.subject["id"]] if item else g.rest_teacher
                minutes = item.minutes if item else key[1]
                if school.busy_mode(teacher, day, start, start + minutes) == "preferred":
                    self.cost.append(v)
                groups_of[teacher].add(g.id)
                works[teacher, day].append((start + minutes, v))
                for t in range(start, start + minutes, school.step):
                    busy[teacher, day, t].append(v)
        for (teacher, _, _), some in busy.items():
            if len(groups_of[teacher]) > 1:
                m.add_at_most_one(some)
        for teacher in groups_of:
            self._free_day(school, school.teachers[teacher], works)
            self._free_afternoon(school, school.teachers[teacher], works)
        self.of_teachers = len(self.cost)
        for g in school.groups:
            keep_rules(m, school, g, self.x[g.id], self.cost)

    def look_for_better(self, school, rules=None):
        """The last goal: good days for the teachers, without losing more than this many preferred rules."""
        if rules is not None:
            self.m.add(cp_model.LinearExpr.sum(self.cost) <= rules)
        m, holes, tired, longest = self.m, [], [], {}
        for (teacher, day), times in self._long_days(school).items():
            before = after = None
            begun, goes_on = {}, {}
            if teacher not in longest:
                longest[teacher] = m.new_int_var(0, 24 * 60 // school.step, "")
            m.add(longest[teacher] >= cp_model.LinearExpr.sum([v for t in times for v in self.busy[teacher, day, t]]))
            for t in range(times[0], times[-1] + school.step, school.step):
                work = self.busy.get((teacher, day, t), [])
                pre, post, hole = (m.new_bool_var("") for _ in range(3))  # has worked by now, works now or later
                for v in work:
                    m.add_implication(v, pre)
                    m.add_implication(v, post)
                if before is not None:
                    m.add_implication(before, pre)
                    m.add_implication(post, after)
                begun[t], goes_on[t] = pre, post
                before, after = pre, post
                if t not in school.noon:
                    m.add(hole >= pre + post - 1 - cp_model.LinearExpr.sum(work))
                    holes.append(hole)
            if school.noon and school.noon[0] - school.step in begun and school.noon.stop in goes_on:
                for t in school.noon:
                    works = m.new_bool_var("")
                    m.add(works >= begun[school.noon[0] - school.step] + goes_on[school.noon.stop]
                          + cp_model.LinearExpr.sum(self.busy.get((teacher, day, t), [])) - 2)
                    tired.append(works)
        total = cp_model.LinearExpr.sum
        days = LONGEST * total([*longest.values()]) + NO_PAUSE * total(tired) + total(holes)
        # With an old timetable, one moved session is worse than any days, and one rule worse than all moves.
        steps = Counter(teacher for (teacher, _), times in self._long_days(school).items() for _ in times)
        move = LONGEST * steps.total() + NO_PAUSE * len(tired) + len(holes) + 1 if self.moved else 0
        rule = move * (len(self.moved) + 1) if self.moved else RULE
        m.minimize(rule * total(self.cost) + move * total(self.moved) + days)

    def _long_days(self, school):
        """{(teacher, day): the times at which there can be a session}, for the types with the rule no_holes."""
        found = defaultdict(list)
        for teacher, day, t in sorted(self.busy, key=lambda at: at[2]):
            if school.kinds[school.teachers[teacher]["kind_id"]]["no_holes"] != "off":
                found[teacher, day].append(t)
        return found

    def judge(self, school, values):
        """(preferred rules not kept, how bad the days are, steps of empty time) of a solution. values: those of all variables."""
        empty, tired, longest = 0, 0, Counter()
        for (teacher, day), times in self._long_days(school).items():
            work = {t for t in times if any(values[v.index] for v in self.busy[teacher, day, t])}
            if work:
                empty += len(set(range(min(work), max(work), school.step)) - work - set(school.noon))
                longest[teacher] = max(longest[teacher], len(work))
                if school.noon and min(work) < school.noon[0] and max(work) >= school.noon.stop:
                    tired += len(work & set(school.noon))
        # A variable of the cost can be 1 without need, so the checker counts what is really broken.
        rules = sum(values[v.index] for v in self.cost[:self.of_teachers])
        for g in school.groups:
            placed = sorted((at for at, v in self.all[g.id].items() if values[v.index]), key=lambda at: at[2])
            week = [[[{"line_id": key, "day_id": day, "start": start} for key, d, start in placed if d == day and a <= start < b]
                     for a, b in some.values()] for day, some in g.periods().items()]
            rules += sum(1 for r in g.rules for _ in TYPES[r.type](r, week))
        return rules, LONGEST * longest.total() + NO_PAUSE * tired + empty, empty

    def _free_day(self, school, teacher, works):
        mode, wanted = school.kinds[teacher["kind_id"]]["free_day"], teacher["free_day_id"]
        if mode == "off" or wanted is not None and wanted not in school.study_days:
            return
        self._one_empty(mode, [[v for _, v in works[teacher["id"], day]]
                               for day in ([wanted] if wanted is not None else school.study_days)])

    def _free_afternoon(self, school, teacher, works):
        mode = school.kinds[teacher["kind_id"]]["free_afternoon"]
        if mode != "off" and school.afternoon is not None:
            self._one_empty(mode, [[v for end, v in works[teacher["id"], day] if end > school.afternoon]
                                   for day in school.study_days])

    def _one_empty(self, mode, times):
        """At least one of these times has no session. times: the variables of the sessions in each."""
        if not all(times):
            return  # one is always empty
        m, choice = self.m, []
        for some in times:
            off = m.new_bool_var("")
            choice.append(off)
            for v in some:
                m.add_implication(off, ~v)
        if mode == "preferred":
            none = m.new_bool_var("")
            choice.append(none)
            self.cost.append(none)
        m.add_bool_or(choice)


class Filler:
    """Step 2: the other sessions of one group, in the gaps that step 1 left."""

    def __init__(self, school, group, placed, old=()):
        self.m = m = cp_model.CpModel()
        minutes = {i.key: i.minutes for i in group.first}
        gaps = []
        for b in group.blocks:
            at = b.start
            for start, end in sorted((start, start + minutes[key]) for key, day, start in placed
                                     if day == b.day and b.start <= start < b.end):
                gaps.append(b._replace(start=at, end=start))
                at = end
            gaps.append(b._replace(start=at))
        gaps = [b for b in gaps if b.start < b.end]
        self.x = place(m, gaps, group.rest, school.step, school.shut(group))
        in_rest = {i.key for i in group.rest}
        keep(m, Group(**{**vars(group), "locked": [s for s in group.locked if s["line_id"] in in_rest]}),
             self.x, lambda s: s["line_id"])

        # Small wishes: hard sessions in the first period of the day, and no name twice on a day.
        period = {(b.day, t): b.period for b in gaps for t in range(b.start, b.end, school.step)}
        first = {}
        for b in group.blocks:
            first[b.day] = min(b.period, first.get(b.day, b.period))
        cost, same, busy = [], defaultdict(list), []
        for (key, day, start), v in self.x.items():
            line = school.lines[key]
            if school.busy_mode(group.rest_teacher, day, start, start + line["minutes"]) == "preferred":
                busy.append(v)
            if school.morning != "off" and line["morning"] and period[day, start] != first[day]:
                cost.append(v)
            if school.subjects[line["subject_id"]]["max_per_day"] > 1:
                same[line["subject_id"], line["label"], day].append(v)
        for some in same.values():
            if len(some) > 1:
                again = m.new_int_var(0, len(some), "")
                m.add(again >= sum(some) - 1)
                cost.append(again)
        stay = _old_places(school, group, old, self.x, lambda line: line["id"])
        moved = [~self.x[at] for at in stay]
        move = sum(i.count for i in group.rest) * 2 + 1
        m.minimize(move * (len(moved) + 1) * cp_model.LinearExpr.sum(busy)  # a rule: worse than all moves
                   + move * cp_model.LinearExpr.sum(moved) + cp_model.LinearExpr.sum(cost))
        for at, v in self.x.items() if stay else ():
            m.add_hint(v, at in stay)


def group_model(school, group, locks=None):
    """The model for all sessions of one group, as if there were no others."""
    m = cp_model.CpModel()
    x = place(m, group.blocks, group.first + group.rest, school.step, school.shut(group))
    keep(m, group, x, lambda s: group.names.get(s["line_id"], s["line_id"]), locks)
    keep_rules(m, school, group, x, [])
    return m


class Each(cp_model.CpSolverSolutionCallback):
    """Hands over the values of all variables, for each solution."""

    def __init__(self, take):
        super().__init__()
        self.take = take

    def on_solution_callback(self):
        self.take(list(self.response_proto.solution))


class Run:
    def __init__(self, data, seconds=60, threads=1, seed=1, report=lambda phase, best, **more: None, old=()):
        """old: the sessions of the timetable that shall change as little as possible, as in timetable()."""
        self.end = time.monotonic() + seconds
        self.school = School(data)
        self.threads, self.seed, self.report, self.old = threads, seed, report, old
        self.possible = set()  # groups that have a timetable when they are alone
        self.proven = False  # whether more time cannot give a better timetable

    def left(self):
        return self.end - time.monotonic()

    def solver(self, m, seconds):
        if seconds <= 0:
            return None, cp_model.UNKNOWN
        s = self._new_solver(seconds)
        return s, self._valid(m, s.solve(m))

    def _new_solver(self, seconds):
        s = cp_model.CpSolver()
        s.parameters.num_workers = self.threads
        s.parameters.random_seed = self.seed
        s.parameters.max_time_in_seconds = seconds
        s.parameters.catch_sigint_signal = False  # else Ctrl+C only ends one search, and the run goes on to save
        return s

    def _valid(self, m, status):
        if status == cp_model.MODEL_INVALID:
            raise RuntimeError(m.validate())
        return status

    def search(self, m, seconds, use):
        """Solve, and call use(values) for each better solution while the search goes on, until it returns False.
        Solutions that come during a call are skipped, but never the newest one."""
        if seconds <= 0:
            return cp_model.UNKNOWN
        s, found, ended = self._new_solver(seconds), queue.SimpleQueue(), False
        with ThreadPoolExecutor(1) as pool:
            solving = pool.submit(s.solve, m, Each(found.put))
            solving.add_done_callback(lambda _: found.put(None))  # after all solutions
            try:
                while not ended:
                    some = [found.get()]
                    while not found.empty():
                        some.append(found.get())
                    ended = some[-1] is None
                    newest = next((values for values in reversed(some) if values), None)
                    if newest and not use(newest):
                        break
            finally:
                s.stop_search()
        return self._valid(m, solving.result())

    def timetable(self):
        """Return (sessions, number of preferred rules not kept). A session is (group, line, day, start, minutes)."""
        self.report("shared", None)
        shared = Shared(self.school, old=self.old)
        best = None  # ((preferred rules not kept, moved sessions, how bad the days are), sessions, values)
        filling = 0  # the time to fill all groups
        unfit = []  # what step 1 may not use again
        # Three searches, each from the best of the one before: any full timetable, then the preferred rules, then the
        # days of the teachers. All at once takes longer until the rules are kept.
        goal, settled = "full", True  # settled: no timetable keeps more rules
        if shared.moved:  # all at once, else the first full timetable is far from the old one
            goal = "days"
            shared.look_for_better(self.school)

        def worth(found):
            rules, _, days = found
            return found if self.old else rules * RULE + days

        def use(values):
            nonlocal best, filling
            if not best:
                self.report("groups", None)
            began = time.monotonic()
            sessions, clauses = self._fill(shared, values)
            unfit.extend(clauses)
            if not sessions:
                return False
            filling = time.monotonic() - began
            rules, days, empty = shared.judge(self.school, values)
            now = rules, len(moved(self.old, sessions)), days
            if not best or worth(now) < worth(best[0]):
                best = now, sessions, values
                self.report("better", rules, sessions=sessions, empty=empty * self.school.step)
            return True

        while self.left() > 2 * filling:
            unfit.clear()
            seconds = self.left() - 2 * filling
            status = self.search(shared.m, seconds / 2 if goal == "rules" else seconds, use)
            for clause in unfit:
                shared.m.add_bool_or(clause)
            if best and (best[0][:2] == (0, 0) if self.old else not worth(best[0])):
                self.proven = True
                break
            if not unfit:
                if goal == "days" or not best:  # the end: proven, nothing fits, or time is up
                    self.proven = settled and status in (cp_model.OPTIMAL, cp_model.INFEASIBLE)
                    break
                if goal == "full" and shared.cost:
                    goal = "rules"
                    shared.m.minimize(cp_model.LinearExpr.sum(shared.cost))
                else:
                    settled = goal == "full" or status == cp_model.OPTIMAL
                    goal = "days"
                    shared.look_for_better(self.school, best[0][0])
            if best:
                shared.m.clear_hints()
                for i, value in enumerate(best[2]):
                    shared.m.add_hint(shared.m.get_int_var_from_proto_index(i), value)
        if best:
            return best[1], best[0][0]
        if self.proven:
            raise Stopped("impossible", "No timetable keeps all strict rules")
        raise Stopped("time", "Time is up before a full timetable was found")

    def _fill(self, shared, values):
        """The sessions of all groups, or None; and for each group that cannot be filled, a clause that forbids
        its arrangement."""
        sessions, unfit = [], []
        for g in self.school.groups:
            x = shared.x[g.id]
            placed = [at for at, v in x.items() if values[v.index]]
            filler = Filler(self.school, g, placed, self.old)
            s, status = self.solver(filler.m, min(3, self.left()))
            if status == cp_model.UNKNOWN:  # forget the small wishes
                filler.m.clear_objective()
                s, status = self.solver(filler.m, self.left())
            if status == cp_model.UNKNOWN:
                return None, unfit
            if status == cp_model.INFEASIBLE:
                self._alone(g)
                unfit.append([~x[at] for at in placed])
            elif not unfit:
                sessions += [(g.id, line, day, start, self.school.lines[line]["minutes"]) for line, day, start in
                             give_lines(self.school, g, placed, self.old) + [at for at, v in filler.x.items() if s.value(v)]]
        return None if unfit else sessions, unfit

    def _alone(self, group):
        """Stop when the group has no timetable even without the other groups: more rounds would not help."""
        if group.id in self.possible:
            return
        m = group_model(self.school, group)
        if self.solver(m, self.left())[1] == cp_model.INFEASIBLE:
            raise Stopped("impossible", f"{group.title}: no timetable, even without the other groups", group.id)
        self.possible.add(group.id)


def blame(data, seconds, seed, alone):
    """Locked sessions that cannot stay together, without one too many, or []: they are not the reason, or time is up.

    alone: the data has one group, and the sessions of its own teacher do not fit either."""
    end = time.monotonic() + seconds
    school, locks = School(data), {}
    if alone:
        [g] = school.groups
        m = group_model(school, g, locks)
    else:
        m = Shared(school, locks).m

    def core(some):
        """Those of some locks that are enough to make it impossible. None: possible, or not known."""
        s = cp_model.CpSolver()
        s.parameters.num_workers = 1  # only one worker names the assumptions
        s.parameters.random_seed = seed
        s.parameters.max_time_in_seconds = max(0.01, min(seconds / 6, end - time.monotonic()))
        m.clear_assumptions()
        m.add_assumptions([m.get_bool_var_from_proto_index(i) for i in some])
        return list(s.sufficient_assumptions_for_infeasibility()) if s.solve(m) == cp_model.INFEASIBLE else None

    found = core(list(locks))
    for i in found or []:
        if i in found and time.monotonic() < end:
            fewer = core([j for j in found if j != i])
            found = found if fewer is None else fewer
    return [locks[i] for i in found or []]


def why(stopped, data, seconds, threads, seed):
    """The reasons in Arabic. If nothing fits: each rule that is enough to relax, found by trying one at a time."""
    title = {g["id"]: next(v["name"] for v in data["levels"] if v["id"] == g["level_id"]) + " " + g["name"]
             for g in data["groups"]}
    if stopped.reason == "locked":
        day, start = stopped.session
        return [reasons.reason("locked", group=title[stopped.group], start=reasons.clock(start),
                               day=next(d["name"] for d in data["days"] if d["id"] == day))]
    if stopped.reason == "time":
        return [reasons.reason("time", seconds=api.counted(round(seconds), "seconds"),
                               longer=api.counted(round(2 * seconds), "seconds"))]
    if stopped.reason != "impossible":
        return [reasons.reason(stopped.reason)]
    if stopped.group:  # it has no timetable even alone, so the others do not matter
        data = data | {"groups": [g for g in data["groups"] if g["id"] == stopped.group]}
    found, end = [], time.monotonic() + seconds
    if any(s["group_id"] in title for s in data["locked"]):
        found += _locked_together(blame(data, seconds / 2, seed, bool(stopped.group)), data, title)
    for key, words, relaxed in relaxations(data):
        if found and key == "relax_locked":
            continue
        left = min(seconds / 6, end - time.monotonic())
        if len(found) == 2 or left <= 0:
            break
        try:
            Run(relaxed, left, threads, seed).timetable()
        except Stopped:
            continue
        found.append(reasons.reason(key, **words))
    if found:
        return found
    return [reasons.reason("impossible_group", group=title[stopped.group]) if stopped.group
            else reasons.reason("impossible")]


def _locked_together(sessions, data, title):
    if not sessions:
        return []
    day = {d["id"]: d["name"] for d in data["days"]}
    return [reasons.locked_together([(title[s["group_id"]], day[s["day_id"]], s["start"]) for s in sessions])]


def relaxations(data):
    """The school with one rule less: (key of the sentence, its words, data). The busiest teachers come first."""
    # Without the wishes, the first full timetable ends the search.
    data = data | {"subjects": [s | {"edge": s["edge"].replace("preferred", "off")} for s in data["subjects"]],
                   "kinds": [k | {rule: k[rule].replace("preferred", "off") for rule in ("free_day", "free_afternoon", "no_holes")}
                             for k in data["kinds"]],
                   "pairs": [p | {rule: p[rule].replace("preferred", "off") for rule in ("same_day", "alternate")}
                             for p in data["pairs"]],
                   "rules": [r for r in data["rules"] if r["mode"] == "strict"],
                   "busy": [b for b in data["busy"] if b["mode"] == "strict"]}

    def change(table, row, **values):
        return data | {table: [r | values if r is row else r for r in data[table]]}

    subject = {s["id"]: s for s in data["subjects"]}
    kinds = {k["id"]: k for k in data["kinds"]}
    level = {g["id"]: g["level_id"] for g in data["groups"]}
    weekly = Counter()
    for n in data["lines"]:
        weekly[n["level_id"], subject[n["subject_id"]]["kind_id"]] += n["minutes"] * n["count"]
    of, minutes = defaultdict(list), Counter()
    for k in data["links"]:
        if k["group_id"] in level and weekly[level[k["group_id"]], k["kind_id"]]:
            of[k["teacher_id"]].append(k)
            minutes[k["teacher_id"]] += weekly[level[k["group_id"]], k["kind_id"]]
    busiest = sorted((t for t in data["teachers"] if minutes[t["id"]]), key=lambda t: -minutes[t["id"]])

    if any(s["group_id"] in level for s in data["locked"]):
        yield "relax_locked", {}, data | {"locked": []}
    for t in busiest:
        for day in data["days"]:
            rest = [b for b in data["busy"] if (b["teacher_id"], b["day_id"]) != (t["id"], day["id"])]
            if len(rest) < len(data["busy"]):
                yield "relax_busy", {"teacher": t["name"], "day": day["name"]}, data | {"busy": rest}
    strict = {k for k in kinds if kinds[k]["free_day"] == "strict"}
    for t in busiest:
        for day in data["days"]:
            if t["kind_id"] in strict and day["id"] == t["free_day_id"]:
                yield ("relax_chosen_day", {"teacher": t["name"], "day": day["name"]},
                       change("teachers", t, free_day_id=None))
    seen = set()
    for t in busiest:
        k = kinds[t["kind_id"]]
        if k["id"] in strict - seen:
            seen.add(k["id"])
            yield "relax_free_day", {"kind": k["name"]}, change("kinds", k, free_day="off")
        if k["free_afternoon"] == "strict" and k["id"] not in seen:
            seen.add(k["id"])
            yield "relax_free_afternoon", {"kind": k["name"]}, change("kinds", k, free_afternoon="off")
        if len(of[t["id"]]) > 1:  # another teacher of the same type for each group
            new = {id(link): -1 - i for i, link in enumerate(of[t["id"]])}
            yield ("relax_teacher", {"teacher": t["name"], "n": api.counted(len(new), "groups")},
                   data | {"teachers": data["teachers"] + [t | {"id": n, "free_day_id": None} for n in new.values()],
                           "links": [k | {"teacher_id": new.get(id(k), k["teacher_id"])} for k in data["links"]]})
    if data["morning"] == "strict":
        yield "relax_morning", {}, data | {"morning": "off"}
    for s in data["subjects"]:
        if s["edge"] == "strict":
            yield "relax_edge", {"subject": s["name"]}, change("subjects", s, edge="off")
    for p in data["pairs"]:
        names = {"a": subject[p["subject_a"]]["name"], "b": subject[p["subject_b"]]["name"]}
        for rule in ("same_day", "alternate"):
            if p[rule] == "strict":
                yield f"relax_{rule}", names, change("pairs", p, **{rule: "off"})
    if len(data["groups"]) == 1:  # else it would always help: a busy teacher gives the whole week on one day
        most = sum(n["count"] for n in data["lines"])
        yield "relax_max_per_day", {}, data | {"subjects": [s | {"max_per_day": most} for s in data["subjects"]]}


def end_with_the_server():
    """The server holds the other end of stdin: when it ends, however that happens, this process ends too."""
    os.read(0, 1)  # not sys.stdin: a thread that waits there breaks the normal end of the process
    os._exit(1)


def main():
    parser = argparse.ArgumentParser(prog="python -m ecole.solve", description="Make the timetable of all groups.")
    # At least 2, also on a PC with 2 processors: one alone finds much worse timetables in the same time.
    parser.add_argument("--threads", type=int, default=max(2, min(4, (os.process_cpu_count() or 1) - 1)))
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--server", action="store_true",
                        help="for the web server: read the school from stdin, print the sessions, save nothing")
    args = parser.parse_args()
    if args.threads < 1 or not args.seconds > 0:
        parser.error("--threads and --seconds must be more than 0")
    sys.stdout.reconfigure(encoding="utf-8")
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C ends the program at once, also inside a search
    began = time.monotonic()
    if args.server:
        school = json.loads(open(0, "rb", closefd=False).readline())  # see Generator.start()
        # Only now that ortools is loaded: on Windows a thread that waits on stdin can block the loading of a DLL.
        threading.Thread(target=end_with_the_server, daemon=True).start()

    def report(phase, best, sessions=None, **more):
        if sessions and args.server:
            more["sessions"] = sessions
        line = {"phase": phase, "best": best, "seconds": round(time.monotonic() - began, 1), **more}
        print(json.dumps(line, ensure_ascii=False), flush=True)

    with closing(db.connect()) as con:
        try:
            if args.server:
                data, old = school["data"], [tuple(s) for s in school["old"]]
                stops = [reasons.Reason(**r) for r in school["stops"]]
            else:
                with con:
                    con.execute("BEGIN")
                    data, old = read(con), []
                    stops = [r for r in reasons.find(con) if r.level == "stop"]
            run = Run(data, args.seconds, args.threads, args.seed, report, old)
            if stops:
                raise Stopped("quick", "The quick checks found what is wrong")
            sessions, best = run.timetable()
            if not args.server:
                report("save", best)
                save(con, data, sessions)
        except Stopped as stopped:
            if stopped.reason == "impossible":
                report("why", None)
            found = stops or why(stopped, data, args.seconds, args.threads, args.seed)
            report("stopped", None, reason=stopped.reason, message=str(stopped), reasons=[r._asdict() for r in found])
            return 1
        report("done", best, groups=len(run.school.groups), proven=run.proven)


if __name__ == "__main__":
    sys.exit(main())
