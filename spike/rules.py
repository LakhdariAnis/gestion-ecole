"""Test of step 401: ways to keep the general rules of sprint/rules.md. Changes nothing in ecole/.

Since step 404 the way named is in ecole/solve.py. The ways named, lines and both need the program of commit fac59c9.

Run: uv run python spike/rules.py <way> [--seed 1] [--seconds 60] [--threads 2] [--save FILE]

today: the program as it is, with its own rules. The rules of the inspector are only counted afterwards.
named: every session of a subject with a rule is placed in step 1. Sessions with the same subject, length and rules
       share one name, so that the solver does not try all their orders.
lines: the same, but each line of the weekly hours has its own name.
fill:  step 1 places only the shared teachers, as today. Step 2 keeps the rules of the other sessions, and tells
       step 1 what the places of the shared sessions cost at least.
both:  one round of fill gives the first full timetable, and named goes on from there.
alone: each group without the others: what the rules cost even then.
test:  judge() on the examples of sprint/rules.md, and the solver against judge() on random small groups.
"""
import argparse
import itertools
import json
import pathlib
import random
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from ortools.sat.python import cp_model

from ecole import assign, check, db, solve
from ecole.generate import Stopped, read

total = cp_model.LinearExpr.sum
TWO = {"together", "next", "not_same_day", "not_after"}  # types that need a set B


class Rule(NamedTuple):
    name: str
    type: str
    mode: str
    a: frozenset  # ids of lines
    b: frozenset = frozenset()
    choice: object = None  # 'first', 'second', 'last', 'either', or days


def inspector(lines, subject):
    """The rules on the sheet of the inspector, as step 409 lists them, and those that the program has today.
    subject: name of a subject -> id."""
    def pick(wanted):
        return frozenset(n["id"] for n in lines if wanted(n))

    def of(*names):
        ids = {subject[name] for name in names}
        return pick(lambda n: n["subject_id"] in ids)

    maths, plain = subject["الرياضيات"], lambda n: n["subject_id"] == subject["الرياضيات"] and not n["label"]
    lesson, exercises = pick(lambda n: plain(n) and n["minutes"] == 60), pick(lambda n: plain(n) and n["minutes"] == 30)
    games = pick(lambda n: n["subject_id"] == maths and n["label"])
    hard = pick(lambda n: n["morning"] and n["subject_id"] != maths)
    structures = pick(lambda n: any(word in n["label"] for word in ("نحوية", "صرف")))
    awakening = of("التربية العلمية والتكنولوجية", "التربية المدنية", "التاريخ", "الجغرافيا", "التربية الفنية")
    sport, french, english = of("التربية البدنية"), of("اللغة الفرنسية"), of("اللغة الإنجليزية")
    islamic, art = of("التربية الإسلامية"), of("التربية الفنية")
    return [
        Rule("sport at an end", "place", "strict", sport, choice="either"),
        Rule("French at an end", "place", "strict", french, choice="either"),
        Rule("English at an end", "place", "strict", english, choice="either"),
        Rule("French, English: not the same day", "not_same_day", "strict", french, english),
        Rule("exercises after their lesson", "together", "strict", lesson, exercises),
        Rule("French, English: not two days in a row", "not_next_day", "preferred", french, english),
        Rule("math lesson in the morning", "part", "preferred", lesson, choice="first"),
        Rule("math exercises in the afternoon", "part", "preferred", exercises, choice="second"),
        Rule("awakening last", "place", "preferred", awakening, choice="last"),
        Rule("no math or structures after art", "not_after", "preferred", art, lesson | exercises | structures),
        Rule("Islamic first in its period", "place", "preferred", islamic, choice="first"),
        Rule("Islamic in the morning", "part", "preferred", islamic, choice="first"),
        Rule("math games on Thursday", "days", "preferred", games, choice=frozenset({5})),
        Rule("hard Arabic in the morning", "part", "preferred", hard, choice="first"),
    ]


# The judge: plain Python, nothing of the solver.

def judge(rules, blocks, sessions):
    """{name of the rule: (broken, counted)} for one group. sessions: (line, day, start, minutes).
    blocks: in the order of the week."""
    days = list(dict.fromkeys(b.day for b in blocks))
    periods = defaultdict(list)  # day -> [the lines of each period, in their order]
    for day in days:
        for number in sorted({b.period for b in blocks if b.day == day}):
            of = [b for b in blocks if (b.day, b.period) == (day, number)]
            periods[day].append([line for line, d, start, _ in sorted(sessions, key=lambda s: s[2])
                                 if d == day and of[0].start <= start < of[-1].end])
    here = {line for line, *_ in sessions}
    found = {}
    active = [r for r in rules if r.mode != "off" and r.a & here
              and (r.type not in TWO or (r.b - r.a) & here)]

    def leans(rule, others, end):
        """Whether all these sessions may stand between a session of the rule and this end."""
        return all(any(r.type == "place" and line in r.a and r.choice in (end, "either")
                       and (r.mode == "strict" or rule.mode == "preferred") for r in active) for line in others)

    for r in active:
        a, b = r.a, r.b - r.a
        broken = counted = 0
        if r.type == "together":
            for day in days:
                worst = have = 0
                for line in itertools.chain(*periods[day]):
                    have += (line in b) - (line in a)
                    worst = max(worst, have)
                broken += worst
        elif r.type == "next":
            for some in itertools.chain(*periods.values()):
                broken += sum(line in b and (i == 0 or some[i - 1] not in a) for i, line in enumerate(some))
        elif r.type == "not_same_day":
            for day in days:
                all_day = set(itertools.chain(*periods[day]))
                broken += bool(all_day & a and all_day & b)
            counted = len(days)
        elif r.type == "not_next_day":
            for one in filter(None, (a & here, b & here)):
                on = [bool(one & set(itertools.chain(*periods[day]))) for day in days]
                broken += sum(x and y for x, y in itertools.pairwise(on))
                counted += len(days) - 1
        elif r.type == "part":
            for day in days:
                for i, some in enumerate(periods[day]):
                    broken += sum(line in a for line in some) * ((i == 0) != (r.choice == "first"))
        elif r.type == "place":
            for some in itertools.chain(*periods.values()):
                for i, line in enumerate(some):
                    broken += line in a and not (r.choice != "last" and leans(r, some[:i], "first")
                                                 or r.choice != "first" and leans(r, some[i + 1:], "last"))
        elif r.type == "not_after":
            for some in itertools.chain(*periods.values()):
                broken += sum(line in b and bool(a & set(some[:i])) for i, line in enumerate(some))
        elif r.type == "days":
            broken = sum(line in a and day not in r.choice for line, day, *_ in sessions)
        if not counted:
            counted = sum(line in (b if r.type in TWO else a) for line, *_ in sessions)
        found[r.name] = broken, counted
    return found


# The rules as conditions of a model.

def add_rules(m, blocks, step, rules, x, minutes, line_of, cost, only=None):
    """x: {(key, day, start): variable, or 1 for a session that has its place}. line_of: key -> a line that stands for it.
    only: the rules to add; the others still count for standing side by side."""
    here = {line_of[key] for key, *_ in x}
    active = [r for r in rules if r.mode != "off" and r.a & here and (r.type not in TWO or (r.b - r.a) & here)]
    days = list(dict.fromkeys(b.day for b in blocks))
    period = defaultdict(list)
    for b in blocks:
        period[b.day, b.period].append(b)
    first = {day: min(p for d, p in period if d == day) for day in days}
    begin = {at: some[0].start for at, some in period.items()}
    end = {at: some[-1].end for at, some in period.items()}
    at_of = {(b.day, t): (b.day, b.period) for b in blocks for t in range(b.start, b.end, step)}
    places = [(line_of[key], day, start, start + minutes[key], v) for (key, day, start), v in x.items()]
    by_period = defaultdict(list)
    for p in places:
        by_period[at_of[p[1], p[2]]].append(p)

    def need(rule, v, *good):
        """v is only right when one of the others is true."""
        if rule.mode == "strict":
            m.add(total(list(good)) >= v)
        else:
            broken = m.new_bool_var("")
            m.add(total([broken, *good]) >= v)
            cost.append(broken)

    def never(rule, v):
        if rule.mode == "strict":
            m.add(total([v]) == 0)
        else:
            broken = m.new_bool_var("")  # one variable of its own: a session can break several rules
            m.add(broken == v)
            cost.append(broken)

    def no_more_than_one(rule, p, q):
        if rule.mode == "strict":
            m.add(total([p, q]) <= 1)
        else:
            broken = m.new_bool_var("")
            m.add(broken >= total([p, q]) - 1)
            cost.append(broken)

    def some_of(variables):
        on = m.new_bool_var("")
        for v in variables:
            m.add(on >= v)
        return on

    chains = {}

    def chain(at, mode, side):
        """{time: true only when all sessions from this end of the period until then may stand at it}"""
        if (at, mode, side) not in chains:
            ok = {r.a for r in active if r.type == "place" and r.choice in (side, "either") and (r.mode == "strict" or mode == "preferred")}
            cover = defaultdict(list)
            for line, _, start, stop, v in by_period[at]:
                if any(line in a for a in ok):
                    for t in range(start, stop, step):
                        cover[t].append(v)
            times = [t for b in period[at] for t in range(b.start, b.end, step)]
            now, found = 1, {}
            for t in times if side == "first" else reversed(times):
                found[t if side == "first" else t + step] = now
                if cover[t] and not (isinstance(now, int) and now == 0):
                    then = m.new_bool_var("")
                    m.add(then <= now)
                    m.add(then <= total(cover[t]))
                    now = then
                else:
                    now = 0
            chains[at, mode, side] = found
        return chains[at, mode, side]

    for r in active if only is None else [r for r in active if r in only]:
        a, b = r.a, r.b - r.a
        if r.type == "together":
            for day in days:
                mine = [p for p in places if p[1] == day and p[0] in a | b]
                surplus = 0
                if r.mode == "preferred" and any(p[0] in b for p in mine):
                    surplus = m.new_int_var(0, len(mine), "")
                    cost.append(surplus)
                for t in sorted({p[2] for p in mine if p[0] in b}):
                    m.add(total([p[4] for p in mine if p[0] in b and p[2] <= t])
                          <= total([p[4] for p in mine if p[0] in a and p[2] <= t]) + surplus)
        elif r.type == "next":
            for at, some in by_period.items():
                before = {n.start: b_.end for b_, n in itertools.pairwise(period[at])}
                for line, _, start, _, v in some:
                    if line in b:
                        stop = before.get(start, start)
                        need(r, v, *(p[4] for p in some if p[0] in a and p[3] == stop))
        elif r.type == "not_same_day":
            for day in days:
                no_more_than_one(r, *(some_of([p[4] for p in places if p[1] == day and p[0] in one]) for one in (a, b)))
        elif r.type == "not_next_day":
            for one in filter(None, (a & here, b & here)):
                on = [some_of([p[4] for p in places if p[1] == day and p[0] in one]) for day in days]
                for p, q in itertools.pairwise(on):
                    no_more_than_one(r, p, q)
        elif r.type == "part":
            for line, day, start, _, v in places:
                if line in a and (at_of[day, start][1] == first[day]) != (r.choice == "first"):
                    never(r, v)
        elif r.type == "place":
            for at, some in by_period.items():
                for line, _, start, stop, v in some:
                    if line in a:
                        good = []
                        if r.choice != "last":
                            good.append(chain(at, r.mode, "first")[start])
                        if r.choice != "first":
                            good.append(chain(at, r.mode, "last")[stop])
                        if not any(isinstance(g, int) and g == 1 for g in good):
                            need(r, v, *good)
        elif r.type == "not_after":
            for at, some in by_period.items():
                seen, until = None, None
                for t in sorted({p[2] for p in some if p[0] in b}):
                    new = [p[4] for p in some if p[0] in a and p[2] < t and (until is None or p[2] >= until)]
                    if new:
                        now = some_of(new)
                        if seen is not None:
                            m.add(now >= seen)
                        seen = now
                    until = t
                    late = [p[4] for p in some if p[0] in b and p[2] == t]
                    if seen is not None:
                        no_more_than_one(r, seen, total(late))
        elif r.type == "days":
            for line, day, _, _, v in places:
                if line in a and day not in r.choice:
                    never(r, v)
    return cost


# The starting school.

class Case:
    def __init__(self):
        self.con = db.start_values()
        assign.assign(self.con, save=True)
        if self.con.in_transaction:
            self.con.execute("COMMIT")
        self.data = read(self.con)
        # The rows of the blocks are in any order; judge() and add_rules() need the one of the week.
        week = {d["id"]: d["pos"] for d in self.data["days"]}
        self.data["blocks"].sort(key=lambda b: (week[b["day_id"]], b["start"]))
        subject = {s["name"]: s["id"] for s in self.data["subjects"]}
        self.rules = inspector(self.data["lines"], subject)
        # The general rules take the place of the old ones.
        self.plain = self.data | {"morning": "off", "pairs": [], "subjects": [s | {"edge": "off"} for s in self.data["subjects"]]}

    def count(self, sessions):
        """{rule: (broken, counted)} of all groups, after ecole/check.py has seen the rest."""
        school = solve.School(self.data)
        found = {r.name: [0, 0] for r in self.rules}
        for g in school.groups:
            for name, both in judge(self.rules, g.blocks, [s[1:] for s in sessions if s[0] == g.id]).items():
                found[name] = [x + y for x, y in zip(found[name], both)]
        self.con.execute("DELETE FROM sessions")
        self.con.executemany("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (?, ?, ?, ?, ?)", sessions)
        broken = check.check(self.con)
        # Where a rule means the same as an old one, the checker of the program must count the same.
        for old, new in (("same_day", "French, English: not the same day"), ("alternate", "French, English: not two days in a row")):
            assert sum(b.rule == old for b in broken) == found[new][0], (old, found[new])
        wrong = Counter((b.rule, b.mode) for b in broken if b.rule not in ("edge", "same_day", "alternate", "morning"))
        empty = sum(minutes for _, minutes in check.empty_time(self.con))
        return found, wrong, empty


def name_rules(school, rules, merge):
    """For the ways named and lines: moves each subject with a rule from step 2 to step 1.
    Returns {group: {key: its lines, one for each session}}."""
    names = {}
    for g in school.groups:
        everything = g.first + g.rest
        ruled = {i.subject["id"] for i in everything for r in rules if r.mode != "off" and i.key in r.a | r.b}
        g.rest = [i for i in g.rest if i.subject["id"] not in ruled]
        classes = defaultdict(list)
        for i in everything:
            if i not in g.rest:
                same = tuple((i.key in r.a, i.key in r.b) for r in rules)
                classes[(i.subject["id"], i.minutes, same) if merge else i.key].append(i)
        g.first, names[g.id] = [], {}
        for some in classes.values():
            key = min(i.key for i in some)
            g.first.append(some[0]._replace(key=key, count=sum(i.count for i in some)))
            names[g.id][key] = [i.key for i in some for _ in range(i.count)]
    return names


def give_names(names, placed):
    """Which line each session of a shared name is: rather not the same one twice on a day."""
    found = []
    for key, lines in names.items():
        left = Counter(lines)
        used = defaultdict(set)
        for _, day, start in sorted((at for at in placed if at[0] == key), key=lambda at: at[1:]):
            line = max((n for n in left if left[n]), key=lambda n: (n not in used[day], left[n], -n))
            left[line] -= 1
            used[day].add(line)
            found.append((line, day, start))
    return found


class Named(solve.Run):
    """The ways named and lines. The rest of the run is the one of today: any timetable, the rules, the days."""

    def __init__(self, data, rules, merge, **options):
        super().__init__(data, **options)
        self.names = name_rules(self.school, rules, merge)

        class Shared(solve.Shared):
            def __init__(shared, school, locks=None, old=()):
                super().__init__(school, locks, old)
                shared.of_teachers = len(shared.cost)
                for g in school.groups:
                    minutes = {i.key: i.minutes for i in g.first}
                    add_rules(shared.m, g.blocks, school.step, rules, shared.x[g.id], minutes, {k: k for k in minutes}, shared.cost)

            def judge(shared, school, values):  # a variable of the cost can be 1 without need: count what is really broken
                _, days, empty = super().judge(school, values)
                lost = sum(values[v.index] for v in shared.cost[:shared.of_teachers])
                for g in school.groups:
                    placed = [(*at, school.lines[at[0]]["minutes"]) for at, v in shared.x[g.id].items() if values[v.index]]
                    lost += sum(n for n, _ in judge(rules, g.blocks, placed).values())
                return lost, days, empty
        self.Shared = Shared

    def timetable(self):
        before, solve.Shared = solve.Shared, self.Shared
        try:
            return super().timetable()
        finally:
            solve.Shared = before

    def _fill(self, shared, values):
        sessions, unfit = super()._fill(shared, values)
        if not sessions:
            return sessions, unfit
        found = []
        for g in self.school.groups:
            mine = [s for s in sessions if s[0] == g.id]
            named = [s[1:4] for s in mine if s[1] in self.names[g.id]]
            found += [s for s in mine if s[1] not in self.names[g.id]]
            found += [(g.id, line, day, start, self.school.lines[line]["minutes"])
                      for line, day, start in give_names(self.names[g.id], named)]
        return found, unfit


class Fill(solve.Run):
    """The way fill. What step 2 learns about a group comes back to step 1 as: with these places, it costs at least
    so much. The fewest places that are enough for this are looked for, so that one answer rules out many arrangements,
    and it holds for every group with the same level and shift."""

    def __init__(self, data, rules, **options):
        super().__init__(data, **options)
        self.rules, self.known, self.learned, self.rounds = rules, {}, 0, 0
        self.once, self.places = False, None  # stop at the first full timetable; where its sessions are, with shared names
        shape = {g["id"]: (g["level_id"], g["shift_id"]) for g in data["groups"]}
        assert not self.school.busy  # else the teachers belong to the shape too
        for g in self.school.groups:
            classes = defaultdict(list)  # one name for equal sessions, as in the way named
            for i in g.rest:
                classes[i.subject["id"], i.minutes, tuple((i.key in r.a, i.key in r.b) for r in rules)].append(i)
            g.names = {min(i.key for i in some): [i.key for i in some for _ in range(i.count)] for some in classes.values()}
            g.rest = [some[0]._replace(key=min(i.key for i in some), count=sum(i.count for i in some)) for some in classes.values()]
            own = {i.key for i in g.rest}
            g.in_1 = [r for r in rules if not (r.a | r.b) & own]
            g.in_2 = [r for r in rules if r not in g.in_1]
            g.minutes, g.shape = {i.key: i.minutes for i in g.first + g.rest}, shape[g.id]

    def group_model(self, g):
        """All sessions of one group, without the places of the shared ones."""
        m, cost = cp_model.CpModel(), []
        x = solve.place(m, g.blocks, g.first + g.rest, self.school.step, self.school.shut(g))
        add_rules(m, g.blocks, self.school.step, self.rules, x, g.minutes, {k: k for k in g.minutes}, cost, only=g.in_2)
        return m, x, [v.index for v in cost]

    def small(self, seconds):
        s = cp_model.CpSolver()
        s.parameters.num_workers, s.parameters.random_seed = 1, self.seed
        s.parameters.max_time_in_seconds = max(0.01, min(seconds, self.left()))
        return s

    def cheapest(self, g, placed):
        """(a proven lowest cost with these places, or None: impossible; the sessions, or None; their cost)."""
        key = g.shape, frozenset(placed)
        if key not in self.known:
            m, x, cost = self.models[g.shape]
            m = m.clone()
            for at in placed:
                m.add(m.get_bool_var_from_proto_index(x[at].index) == 1)
            m.minimize(total([m.get_int_var_from_proto_index(i) for i in cost]))
            s = self.small(3)
            status = s.solve(m)
            if status == cp_model.INFEASIBLE:
                self.known[key] = None, None, None
            elif status in solve.FOUND:
                values = s.response_proto.solution
                self.known[key] = round(s.best_objective_bound), [at for at, v in x.items() if values[v.index]], round(s.objective_value)
            else:
                return 0, None, None  # time is up
        return self.known[key]

    def core(self, g, placed, bound):
        """The fewest of these places with which the group still costs so much (None: is impossible)."""
        m, x, cost = self.models[g.shape]
        m = m.clone()
        if bound is not None:
            m.add(total([m.get_int_var_from_proto_index(i) for i in cost]) <= bound - 1)
        at_of = {x[at].index: at for at in placed}

        def enough(some):
            m.clear_assumptions()
            m.add_assumptions([m.get_bool_var_from_proto_index(x[at].index) for at in some])
            s = self.small(1)
            return [at_of[i] for i in s.sufficient_assumptions_for_infeasibility()] if s.solve(m) == cp_model.INFEASIBLE else None

        found, until = enough(placed) or list(placed), time.monotonic() + 1
        for at in list(found):  # fewer places teach more, but not for more than a second
            if at in found and time.monotonic() < until:
                found = enough([p for p in found if p != at]) or found
        return found

    def exact(self, shared, group_cost, values):
        """The same places, with no variable of the cost at 1 without need: else the next search cannot begin there."""
        m = shared.m.clone()
        for v in [*group_cost.values(), *(v for x in shared.x.values() for v in x.values())]:
            m.add(m.get_int_var_from_proto_index(v.index) == values[v.index])
        m.minimize(total([m.get_int_var_from_proto_index(v.index) for v in shared.cost]))
        s = self.small(5)
        return list(s.response_proto.solution) if s.solve(m) in solve.FOUND else values

    def timetable(self):
        school = self.school
        shared = solve.Shared(school)
        teachers, self.models, group_cost = list(shared.cost), {}, {}
        for g in school.groups:
            if g.shape not in self.models:
                self.models[g.shape] = self.group_model(g)
            minutes = {i.key: i.minutes for i in g.first}
            add_rules(shared.m, g.blocks, school.step, g.in_1, shared.x[g.id], minutes, {k: k for k in minutes}, shared.cost)
            group_cost[g.id] = shared.m.new_int_var(0, 200, "")
        shared.cost += group_cost.values()
        best, lessons, taught = None, [], set()  # best: ((rules, days), sessions, values)
        goal, filling = "full", 0

        def use(values):
            nonlocal best, filling
            began, rules = time.monotonic(), sum(values[v.index] for v in teachers)
            placed = {g.id: [at for at, v in shared.x[g.id].items() if values[v.index]] for g in school.groups}
            shapes = {(g.shape, frozenset(placed[g.id])): g for g in school.groups}
            list(pool.map(lambda g: self.cheapest(g, placed[g.id]), shapes.values()))
            sessions, wrong = [], []
            for g in school.groups:
                bound, found, _ = self.cheapest(g, placed[g.id])
                if bound is None or bound > values[group_cost[g.id].index]:
                    wrong.append((g, placed[g.id], bound))
                if found is None:
                    sessions = None
                elif sessions is not None:
                    named = give_names(g.names, [at for at in found if at[0] in g.names])
                    mine = [(k, d, t, school.lines[k]["minutes"]) for k, d, t in [at for at in found if at[0] not in g.names] + named]
                    rules += sum(n for n, _ in judge(self.rules, g.blocks, mine).values())
                    sessions += [(g.id, *s) for s in mine]
            if sessions:
                filling = time.monotonic() - began
                _, days, empty = shared.judge(school, values)
                if not best or (rules, days) < best[0]:
                    values = list(values)
                    for g in school.groups:
                        values[group_cost[g.id].index] = self.cheapest(g, placed[g.id])[2]
                    best = (rules, days), sessions, values
                    self.report("better", rules, sessions=sessions, empty=empty * school.step)
                    self.places = {g.id: set(self.cheapest(g, placed[g.id])[1]) for g in school.groups}
                    if self.once:
                        return False
            different = {(g.shape, frozenset(some)): (g, some, bound) for g, some, bound in wrong}
            lessons.extend(pool.map(lambda one: (one[0], self.core(*one), one[2]), different.values()))
            return not wrong

        with solve.ThreadPoolExecutor(self.threads) as pool:
            start = time.monotonic()
            seconds = self.left()
            while self.left() > 2 * filling + 0.5:
                self.rounds += 1
                lessons.clear()
                until = self.left() - 2 * filling
                if goal == "rules":  # at most a third of the time for the rules, as long as there are lessons
                    until = min(until, max(1, seconds / 3 - (time.monotonic() - start)))
                status = self.search(shared.m, until, use)
                if best and self.once:
                    break
                for g, core, bound in lessons:
                    for other in school.groups:
                        if other.shape != g.shape or (other.id, bound, frozenset(core)) in taught:
                            continue
                        taught.add((other.id, bound, frozenset(core)))
                        self.learned += 1
                        away = total([1 - shared.x[other.id][at] for at in core])
                        if bound is None:
                            shared.m.add(away >= 1)
                        else:
                            shared.m.add(group_cost[other.id] >= bound - bound * away)
                if best and goal == "full":
                    goal = "rules"
                    shared.m.minimize(total(shared.cost))
                    best = *best[:2], self.exact(shared, group_cost, best[2])
                elif goal == "rules" and (not lessons or time.monotonic() - start > seconds / 3):
                    self.fewest = best[0][0] if not lessons and status == cp_model.OPTIMAL else None  # proven
                    goal, self.rules_after = "days", round(time.monotonic() - start, 1)
                    best = *best[:2], self.exact(shared, group_cost, best[2])
                    shared.look_for_better(school, sum(best[2][v.index] for v in shared.cost))
                elif goal == "days" and not lessons or not best and not lessons:
                    self.proven = status in (cp_model.OPTIMAL, cp_model.INFEASIBLE)
                    break
                if best:
                    shared.m.clear_hints()
                    for i, value in enumerate(best[2]):
                        shared.m.add_hint(shared.m.get_int_var_from_proto_index(i), value)
        if not best:
            raise Stopped("time", "Time is up before a full timetable was found")
        return best[1], best[0][0]


class Both(Named):
    """The way both. No lessons are needed: they only matter when fill goes on."""

    def __init__(self, data, rules, **options):
        super().__init__(data, rules, True, **options)
        self.fill = Fill(data, rules, **options)
        self.fill.once = True

    def timetable(self):
        try:
            self.fill.timetable()
        except Stopped as stopped:
            if stopped.reason != "time":
                raise
        begin, Shared = self.fill.places, self.Shared

        class Begun(Shared):
            def __init__(shared, school, locks=None, old=()):
                super().__init__(school, locks, old)
                for g in school.groups:
                    for at, v in shared.x[g.id].items() if begin else ():
                        shared.m.add_hint(v, at in begin[g.id])
        self.Shared = Begun
        return super().timetable()


def run(way, seed, seconds, threads, save=None):
    case, began, seen = Case(), time.monotonic(), []

    def report(phase, best, sessions=None, **more):
        if sessions:
            seen.append((round(time.monotonic() - began, 1), best))

    options = {"seconds": seconds, "threads": threads, "seed": seed, "report": report}
    maker = {"today": lambda: solve.Run(case.data, **options),
             "named": lambda: Named(case.plain, case.rules, True, **options),
             "lines": lambda: Named(case.plain, case.rules, False, **options),
             "both": lambda: Both(case.plain, case.rules, **options),
             "fill": lambda: Fill(case.plain, case.rules, **options)}[way]()
    result = {"way": way, "seed": seed}
    try:
        sessions, best = maker.timetable()
    except Stopped as stopped:
        return result | {"stopped": stopped.reason, "end": round(time.monotonic() - began, 1), "rounds": getattr(maker, "rounds", None)}
    end = round(time.monotonic() - began, 1)
    found, wrong, empty = case.count(sessions)
    strict = {r.name for r in case.rules if r.mode == "strict"}
    result |= {"first": seen[0], "end": end, "last_better": seen[-1][0], "proven": maker.proven, "solver_says": best,
               "strict_broken": sum(n for (_, mode), n in wrong.items() if mode == "strict") + sum(found[r][0] for r in strict),
               "teachers_preferred": sum(n for (_, mode), n in wrong.items() if mode == "preferred"),
               "rules_preferred": sum(n for r, (n, _) in found.items() if r not in strict),
               "empty_minutes": empty, **{k: getattr(maker, k, None) for k in ("rounds", "learned", "rules_after", "fewest")},
               "rules": {r: f"{all_ - n} / {all_}" for r, (n, all_) in found.items()}, "seen": seen}
    if way != "today":  # what the solver thinks it lost may be more than what the judge finds, never less
        assert result["teachers_preferred"] + result["rules_preferred"] <= best, result
    if save:  # a school file, to look at the sheets with the program
        with closing(sqlite3.connect(save)) as file:
            case.con.backup(file)
    return result


def alone():
    """What the rules cost for each group when it has all teachers for itself, and which rules pay."""
    case = Case()
    school = solve.School(case.plain)
    everything = 0
    for g in school.groups:
        def cheapest(rules):
            m, cost = cp_model.CpModel(), []
            items = g.first + g.rest
            minutes = {i.key: i.minutes for i in items}
            x = solve.place(m, g.blocks, items, school.step, school.shut(g))
            add_rules(m, g.blocks, school.step, rules, x, minutes, {k: k for k in minutes}, cost)
            m.minimize(total(cost))
            s = cp_model.CpSolver()
            s.parameters.max_time_in_seconds, s.parameters.num_workers = 30, 8
            status = s.solve(m)
            if status not in solve.FOUND:
                return None, None, s.status_name(status)
            sessions = [(key, day, start, minutes[key]) for (key, day, start), v in x.items() if s.value(v)]
            return round(s.objective_value), sessions, s.status_name(status)

        cost, sessions, status = cheapest(case.rules)
        everything += cost or 0
        print(g.title, cost, status, {r: n for r, (n, _) in judge(case.rules, g.blocks, sessions).items() if n} if sessions else "")
        if cost:  # without one rule: how much of the cost is gone
            print("   without:", {r.name: cheapest([q for q in case.rules if q is not r])[0] for r in case.rules if r.mode == "preferred"})
    print("all groups", everything)


# Tests of the judge and of the conditions.

def test():
    block = solve.Block
    two = [block(1, 1, 0, 60), block(1, 1, 70, 130), block(1, 2, 200, 260), block(2, 1, 0, 60), block(3, 1, 0, 60)]
    A, B, C = 1, 2, 3

    def says(type, *sessions, choice=None, mode="preferred", others=(), b=(B,)):
        rule = Rule("r", type, mode, frozenset({A}), frozenset(b) if type in TWO or type == "not_next_day" else frozenset(), choice)
        return judge([rule, *others], two, [(line, day, start, 20) for line, day, start in sessions])["r"][0]

    def day(*lines, at=(0, 20, 40)):
        return [(line, 1, start) for line, start in zip(lines, at)]

    noon = (0, 20, 200)
    assert says("together", *day(A, C, B, at=noon)) == 0 and says("together", *day(A, B, B, at=noon)) == 1
    assert says("together", *day(B, C, A, at=noon)) == 1 and says("together", *day(A, A, B), (B, 1, 200)) == 0
    assert says("together", (A, 1, 0), (B, 2, 0)) == 1
    assert says("next", *day(C, A, B)) == 0 and says("next", *day(C, A, B, at=(0, 40, 70))) == 0
    assert says("next", *day(A, C, B)) == 1 and says("next", *day(A, B, at=(40, 200))) == 1
    assert says("next", *day(B, A)) == 1 and says("next", *day(A, B, B)) == 1
    assert says("not_same_day", (A, 1, 0), (B, 2, 0)) == 0 and says("not_same_day", *day(A, C, B, at=noon)) == 1
    assert says("not_next_day", (A, 1, 0), (B, 2, 0), (A, 3, 0)) == 0 and says("not_next_day", (A, 1, 0), (A, 2, 0)) == 1
    assert says("part", *day(C, A), choice="first") == 0 and says("part", *day(C, C, A, at=noon), choice="first") == 1
    assert says("part", (A, 2, 0), choice="second") == 1 and says("part", *day(C, C, A, at=noon), choice="second") == 0
    assert says("not_after", *day(B, C, A), (B, 1, 200)) == 0 and says("not_after", *day(A, C, B)) == 1
    assert says("not_after", *day(A, B, B)) == 2 and says("not_after", *day(A, B, at=(40, 70))) == 1
    assert says("days", (A, 3, 0), choice={3}) == 0 and says("days", (A, 1, 0), choice={3}) == 1
    sport = Rule("s", "place", "strict", frozenset({B}), choice="either")

    def ends(*lines):  # A is civic education, B is sport
        got = judge([Rule("c", "place", "preferred", frozenset({A}), choice="last"), sport], two[3:4],
                    [(line, 2, i * 15, 15) for i, line in enumerate(lines)])
        return got["c"][0], got["s"][0]

    assert ends(C, C, A, B) == (0, 0) and ends(B, C, C, A) == (0, 0)
    assert ends(C, C, B, A) == (0, 1) and ends(C, A, C, B) == (1, 0)
    print("examples of sprint/rules.md: right")

    dice, done = random.Random(1), Counter()
    blocks = [block(1, 1, 0, 30), block(1, 1, 40, 60), block(1, 2, 90, 120), block(2, 1, 0, 60), block(3, 1, 0, 30), block(3, 2, 60, 90)]
    subject = {"edge": "off", "max_per_day": 9}
    for _ in range(400):
        # Tiles of 10 and 20 minutes that fill the 200 minutes. A line is a letter.
        lengths = {line: dice.choice((10, 20)) for line in range(1, 6)}
        count = Counter()
        while (left := 200 - sum(lengths[n] * c for n, c in count.items())) > 0:
            fits = [n for n in lengths if lengths[n] <= left]
            if not fits:
                break
            count[dice.choice(fits)] += 1
        if left:
            continue
        rules = []
        for i in range(dice.randint(1, 5)):
            type = dice.choice(("together", "next", "not_same_day", "not_next_day", "part", "place", "place", "not_after", "days"))
            some = lambda: frozenset(dice.sample(range(1, 6), dice.randint(1, 2)))
            choice = {"part": ("first", "second"), "place": ("first", "last", "either"), "days": ({1}, {2, 3})}.get(type, (None,))
            rules.append(Rule(str(i), type, dice.choice(("strict", "preferred", "preferred", "off")), some(),
                              some() if type in TWO or type == "not_next_day" else frozenset(), dice.choice(choice)))
        m, cost = cp_model.CpModel(), []
        items = [solve.Item(n, subject | {"id": n}, lengths[n], c) for n, c in count.items()]
        x = solve.place(m, blocks, items, 10, lambda *_: False)
        add_rules(m, blocks, 10, rules, x, lengths, {n: n for n in lengths}, cost)
        # 1. What the solver finds: no strict rule broken, and the same count.
        m.minimize(total(cost))
        s = cp_model.CpSolver()
        s.parameters.num_workers, s.parameters.max_time_in_seconds = 4, 20
        status = s.solve(m)
        if status in solve.FOUND:
            sessions = [(*at, lengths[at[0]]) for at, v in x.items() if s.value(v)]
            got = judge(rules, blocks, sessions)
            assert not any(got[r.name][0] for r in rules if r.mode == "strict" and r.name in got), (rules, sessions)
            assert sum(n for n, _ in got.values()) == s.objective_value or status != cp_model.OPTIMAL, (rules, sessions, got, s.objective_value)
        # 2. Any timetable: the model allows it exactly when the judge finds no strict rule broken, at the same cost.
        free = cp_model.CpModel()
        y = solve.place(free, blocks, items, 10, lambda *_: False)
        free.maximize(total([dice.randint(0, 9) * v for v in y.values()]))
        if s.solve(free) not in solve.FOUND:
            continue
        chosen = {at for at, v in y.items() if s.value(v)}
        got = judge(rules, blocks, [(*at, lengths[at[0]]) for at in chosen])
        for at, v in x.items():
            m.add(v == (at in chosen))
        status = s.solve(m)
        broken = any(got[r.name][0] for r in rules if r.mode == "strict" and r.name in got)
        assert (status == cp_model.INFEASIBLE) == broken, (rules, sorted(chosen, key=lambda at: at[1:]), got)
        if not broken:
            assert s.objective_value == sum(n for n, _ in got.values()), (rules, sorted(chosen, key=lambda at: at[1:]), got, s.objective_value)
        done["strict broken" if broken else "allowed"] += 1
    print("random groups, solver and judge agree:", dict(done))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("way", choices=("today", "named", "lines", "fill", "both", "alone", "test"))
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--save")
    args = parser.parse_args()
    if args.way in ("alone", "test"):
        return {"alone": alone, "test": test}[args.way]()
    print(json.dumps(run(args.way, args.seed, args.seconds, args.threads, args.save), ensure_ascii=False))


if __name__ == "__main__":
    main()
