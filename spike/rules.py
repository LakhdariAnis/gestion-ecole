"""The general rules of sprint/rules.md, short and without the program: the reference for ecole/check.py and ecole/solve.py.

Run: uv run python spike/rules.py test
     uv run python spike/rules.py school FOLDER

test:   judge() on the examples of sprint/rules.md, and the conditions of a model against judge() on random small groups.
school: a new school file in FOLDER, with rooms, teachers, and the rules on the sheet of the inspector. To measure:
        ECOLE_DATA=FOLDER uv run python -m ecole.solve --threads 2 --seed 1, then python -m ecole.check.
The ways to solve that step 401 compared are in the commit fac59c9.
"""
import argparse
import itertools
import os
import pathlib
import random
import sys
from collections import Counter, defaultdict
from contextlib import closing
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from ortools.sat.python import cp_model

from ecole import api, assign, db, solve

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
    hard = pick(lambda n: n["hard"] and n["subject_id"] != maths)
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


def school(folder):
    """The starting school with the rules of the inspector in the place of its own."""
    os.environ["ECOLE_DATA"] = folder
    if db.path().exists():
        sys.exit(f"{db.path()} is there already")
    with closing(db.connect()) as con:
        assign.assign(con, save=True)
        lines = [dict(n) for n in con.execute(f"SELECT n.*, {api.IS_HARD} AS hard FROM lines n")]
        rules = inspector(lines, {s["name"]: s["id"] for s in con.execute("SELECT * FROM subjects")})
        with con:
            con.execute("DELETE FROM rules")
            sets = {}
            for r in rules:
                for some in filter(None, (r.a, r.b)):
                    if some not in sets:
                        sets[some], = con.execute("INSERT INTO sets (name) VALUES (?) RETURNING id", [f"set {len(sets) + 1}"]).fetchone()
                        con.executemany("INSERT INTO members (set_id, line_id) VALUES (?, ?)", [(sets[some], n) for n in sorted(some)])
                row, = con.execute("INSERT INTO rules (type, mode, set_a, set_b, choice) VALUES (?, ?, ?, ?, ?) RETURNING id", [
                    r.type, r.mode, sets[r.a], sets.get(r.b), "" if r.type == "days" else r.choice or ""]).fetchone()
                con.executemany("INSERT INTO rule_days VALUES (?, ?)", [(row, day) for day in (r.choice if r.type == "days" else ())])
                print(f"rule {row}: {r.name} ({r.mode})")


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
    subject = {"max_per_day": 9}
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
    parser.add_argument("what", choices=("test", "school"))
    parser.add_argument("folder", nargs="?")
    args = parser.parse_args()
    if args.what == "school":
        if not args.folder:
            parser.error("school needs a folder")
        return school(args.folder)
    test()


if __name__ == "__main__":
    main()
