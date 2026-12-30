"""The order in the week (sprint/rules.md): what it means, and the ways to keep it that step 501 compared.

Run: uv run python spike/order.py test                      the examples of sprint/rules.md, model against judge
     uv run python spike/order.py alone [MODE]              each kind of group without the others: the preferred rules it must lose
     uv run python spike/order.py run WAY MODE SEED FILE    one search, its numbers as a line of JSON into FILE

today:  the program as it is. The order is only counted.
swap:   the search of today. In each timetable it finds, the sessions of the subject exchange places of the same length.
refill: the search of today. In each timetable it finds, all sessions of the teacher of one group are placed again.
named:  the order is in the model for all groups, and in its early start.
both:   named, and in each timetable it finds, all sessions of the teacher of one group are placed again.
ecole/ does not know the order: this file puts it into the classes of ecole/solve.py from outside.
That was in step 501. Since step 503 ecole/solve.py keeps the order itself: run and alone only work with the code of step 501.
"""
import itertools
import json
import os
import pathlib
import random
import resource
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import lru_cache
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from ortools.sat.python import cp_model

from ecole import assign, check, db, generate, solve

total = cp_model.LinearExpr.sum
ANY, DAY, NEXT = "any time later", "same day", "directly after"


class Order(NamedTuple):
    mode: str  # 'strict', 'preferred', or 'wish': strict, but a way that cannot promise it only gives it a great weight
    boxes: tuple  # of {line: how many of its sessions}
    arrows: tuple  # between two boxes, so one less

    def cards(self):
        return sum(sum(box.values()) for box in self.boxes)


# Examples, not what the school wants. Year 2 is sprint/drafts/order-boxes.png, the others are made up like it.
READING_4 = ([["فهم المنطوق", "تعبير شفوي"], ["إنتاج شفوي"], ["قراءة أداء وفهم"], ["قراءة وظاهرة نحوية"],
              ["قراءة وظاهرة صرفية / إملائية"], ["مطالعة"], ["إنتاج كتابي"]], [DAY, ANY, ANY, ANY, ANY, NEXT])
EXAMPLES = {
    1: ([["فهم المنطوق", "تعبير شفوي"], ["إنتاج شفوي"], ["قراءة", "كتابة"], ["قراءة", "كتابة"], ["تطبيقات", "إملاء"],
         ["تطبيقات"], ["قراءة إجمالية"], ["إدماج"]], [DAY, ANY, ANY, ANY, ANY, ANY, NEXT]),
    2: ([["فهم المنطوق", "تعبير شفوي"], ["إنتاج شفوي"], ["قراءة", "كتابة"], ["قراءة", "إملاء"], ["قراءة", "كتابة"],
         ["قراءة", "إملاء"], ["قراءة إتقان"], ["إدماج"]], [DAY, ANY, ANY, ANY, ANY, ANY, NEXT]),
    3: ([["فهم المنطوق", "تعبير شفوي"], ["إنتاج شفوي"], ["قراءة أداء وفهم"], ["قراءة وقواعد نحوية"],
         ["قراءة وصرف / إملاء"], ["مطالعة"], ["إنتاج كتابي"]], [DAY, ANY, ANY, ANY, ANY, NEXT]),
    4: READING_4, 5: READING_4}


def examples(data, mode):
    """{level: its order}"""
    found = {}
    for level, (boxes, arrows) in EXAMPLES.items():
        line = {n["label"]: n["id"] for n in data["lines"] if n["level_id"] == level and n["label"]}
        found[level] = Order(mode, tuple(Counter(line[label] for label in box) for box in boxes), tuple(arrows))
    return found


# The judge: plain Python, nothing of the solver.

def judge(order, week):
    """The places in the week of the sessions that keep the order: {number of the session: box}, and how many are broken.
    week: for each day its periods, for each period its lines in the order of time."""
    flat = [(line, d, (d, p), i) for d, day in enumerate(week) for p, some in enumerate(day) for i, line in enumerate(some)]
    boxes, last_box = order.boxes, len(order.boxes) - 1

    def fits(arrow, before, after):
        (_, day, period, i), (_, day2, period2, i2) = flat[before], flat[after]
        return arrow == ANY or arrow == DAY and day == day2 or arrow == NEXT and period == period2 and i2 == i + 1

    @lru_cache(None)
    def best(n, box, used, before, last):
        """From session n on: (kept, minus broken arrows; the kept ones). before, last: the last kept session of the box
        before and of this one."""
        ways = []
        if n < len(flat):
            line = flat[n][0]
            if used.count(line) < boxes[box][line]:
                broken = last is None and before is not None and not fits(order.arrows[box - 1], before, n)
                score, kept = best(n + 1, box, tuple(sorted(used + (line,))), before, n)
                ways.append((score + 1 - broken, ((n, box, broken),) + kept))
        if box < last_box:
            ways.append(best(n, box + 1, (), last, None))
        if n < len(flat):
            ways.append(best(n + 1, box, used, before, last))
        return max(ways, key=lambda way: way[0], default=(0, ()))

    score, kept = best(0, 0, (), None, None)
    return {n: box for n, box, broken in kept if not broken}, order.cards() - score


def broken_in(rule, week):
    """For check.TYPES: one thing for each broken session. A strict order that a way only wishes for weighs more."""
    _, n = judge(rule.choice, [[[s["line_id"] for s in some] for some in day] for day in week])
    return range(n * WEIGHT.get(rule.choice.mode, 1))


WEIGHT = {"wish": 20}  # as many preferred rules is one broken session worth


# The order as conditions of a model.

def add_order(m, order, blocks, key_of, x, minutes, cost):
    """x: {(key, day, start): variable}. key_of: line -> its key. Lines that share a key have all their sessions in one box."""
    boxes = [Counter() for _ in order.boxes]
    for box, some in zip(boxes, order.boxes):
        for line, n in some.items():
            box[key_of(line)] += n
    days = list(dict.fromkeys(b.day for b in blocks))
    period = {(b.day, t): (b.day, b.period) for b in blocks for t in range(b.start, b.end)}
    over_break = {(b.day, b.start): a.end for a, b in itertools.pairwise(blocks) if (a.day, a.period) == (b.day, b.period)}
    ours = [at for at in x if any(at[0] in box for box in boxes)]
    times = sorted({at[1:] for at in ours}, key=lambda at: (days.index(at[0]), at[1]))
    strict, weight = order.mode == "strict", WEIGHT.get(order.mode, 1)

    # passed[k][time]: the week is past box k by then. So each time belongs to one box, and the boxes follow each other.
    passed = [dict.fromkeys(times, 1), *({t: m.new_bool_var("") for t in times} for _ in boxes[1:]), dict.fromkeys(times, 0)]
    for k in range(1, len(boxes)):
        for a, b in itertools.pairwise(times):
            m.add_implication(passed[k][a], passed[k][b])
        if k > 1:
            for t in times:
                m.add_implication(passed[k][t], passed[k - 1][t])

    kept = []  # for each box {(key, day, start): 1 when this session is one of the box}
    for k, box in enumerate(boxes):
        mine = {}
        for at in ours:
            if at[0] in box:
                y = mine[at] = m.new_bool_var("")
                m.add_implication(y, x[at])
                m.add(y <= passed[k][at[1:]])
                m.add(y <= 1 - passed[k + 1][at[1:]])
        kept.append(mine)
        for key, n in box.items():
            some = total([y for at, y in mine.items() if at[0] == key])
            if strict:
                m.add(some == n)
            else:
                m.add(some <= n)
                short = m.new_int_var(0, n, "")
                m.add(short >= n - some)
                cost += [short] * weight

    for k, arrow in enumerate(order.arrows):
        if arrow == ANY:
            continue
        ends, starts = defaultdict(list), defaultdict(list)
        for (key, day, start), y in kept[k].items():
            ends[day if arrow == DAY else (period[day, start], start + minutes[key])].append(y)
        for (key, day, start), y in kept[k + 1].items():
            starts[day if arrow == DAY else (period[day, start], over_break.get((day, start), start))].append(y)
        choice = []
        for at in ends.keys() & starts.keys():
            here = m.new_bool_var("")
            m.add(here <= total(ends[at]))
            m.add(here <= total(starts[at]))
            choice.append(here)
        if not strict:
            broken = m.new_bool_var("")
            cost += [broken] * weight
            choice.append(broken)
            for mine in kept[k], kept[k + 1]:  # a box with no session left is counted already
                none = m.new_bool_var("")
                for y in mine.values():
                    m.add_implication(none, ~y)
                choice.append(none)
        m.add_bool_or(choice)


# The ways: ecole/solve.py with the order put into it.

def rule_of(order, type, lines):
    return solve.Rule(-1, type, "preferred", frozenset(lines), frozenset(), order, frozenset(), "", "", frozenset(), frozenset())


def with_order(way, orders):
    """Changes the module ecole.solve in this process. Returns the class of the run."""
    check.TYPES |= {"order": broken_in, "split": lambda rule, week: ()}
    if way in ("swap", "refill"):
        orders = {level: o._replace(mode="wish") if o.mode == "strict" else o for level, o in orders.items()}
    base_school, base_rules, base_run = solve.School, solve.keep_rules, solve.Run

    def boxed(school, level):
        """The rule of a level, and one for each kind of session: sessions of different boxes never share a name."""
        order, kinds = orders[level], defaultdict(list)
        lines = [n for n in school.lines.values() if n["level_id"] == level]
        subject = {school.lines[n]["subject_id"] for box in order.boxes for n in box}
        lines = [n for n in lines if n["subject_id"] in subject]
        for n in lines:
            of = {k: box[n["id"]] for k, box in enumerate(order.boxes) if box[n["id"]]}
            alone = n["id"] if len(of) > 1 or of and sum(of.values()) < n["count"] else None
            kinds[tuple(of), alone].append(n["id"])
        return [rule_of(order, "order", [n["id"] for n in lines])] + [rule_of(order, "split", some) for some in kinds.values()]

    class School(base_school):
        """in_model: the order gives names to the sessions, and is in every model."""
        in_model = way in ("named", "both")

        def _rules(self, data, level):
            return super()._rules(data, level) + (boxed(self, level) if self.in_model and level in orders else [])

        def __init__(self, data, early=False):
            super().__init__(data, early)
            self.level = {g["id"]: g["level_id"] for g in data["groups"]}
            if not self.in_model:  # only counted
                for g in self.groups:
                    g.rules = g.rules + [rule_of(orders[self.level[g.id]], "order", ())]

    def keep_rules(m, school, group, rules, x, cost):
        base_rules(m, school, group, rules, x, cost)
        for r in rules if school.in_model else ():
            if r.type == "order":
                minutes = {i.key: i.minutes for i in group.first + group.rest}
                add_order(m, r.choice, group.blocks, group.key, x, minutes, cost)

    solve.School, solve.keep_rules = School, keep_rules
    class Longer(base_run):
        """The early start needs 5 to 6 s with an order, and its tenth of the time would end just before."""
        early = False

        def left(self):
            return super().left() * (2 if self.early else 1)

        def _begin(self):
            self.early = School.in_model
            try:
                return super()._begin()
            finally:
                self.early = False

    if way == "named":
        return Longer

    class Named(School):
        in_model = True

    class Run(Longer):
        """Each timetable is made better group by group: the teacher of a group has no other, so nothing else changes."""

        def __init__(self, data, *args, **options):
            super().__init__(data, *args, **options)
            self.by_name = Named(data, early=True)
            self.known = {}  # what a group got before for the same places

        def better(self, sessions, end):
            groups = self.by_name.groups
            with ThreadPoolExecutor(self.threads) as pool:
                found = pool.map(lambda g: self.group_again(g, [s for s in sessions if s[0] == g.id], end), groups)
                return list(itertools.chain(*found))

        def group_again(self, g, mine, end):
            school, first = self.by_name, {i.key for i in g.first}
            subject = {school.lines[n]["subject_id"] for box in orders[school.level[g.id]].boxes for n in box}
            ours = [s for s in mine if school.lines[s[1]]["subject_id"] in subject]
            fixed = [s for s in mine if (s not in ours if way == "swap" else g.key(s[1]) in first)]
            places = {s[2:] for s in ours} if way == "swap" else set()
            known = g.id, frozenset(fixed), frozenset(places)
            if known in self.known:
                return self.known[known]
            cost = []
            m, x = solve.group_model(school, g, placed=[(g.key(line), day, start) for _, line, day, start, _ in fixed], cost=cost)
            if way == "swap":
                length = {i.key: i.minutes for i in g.rest if i.subject["id"] in subject}
                for (key, day, start), v in x.items():
                    if key in length and (day, start, length[key]) not in places:
                        m.add(v == 0)
            m.minimize(total(cost))
            now = {(g.key(line), day, start) for _, line, day, start, _ in mine}
            for at, v in x.items():
                m.add_hint(v, at in now)
            s = self._new_solver(max(0.01, min(1, end - time.monotonic())))
            s.parameters.num_workers = 1
            if self._valid(m, s.solve(m)) not in solve.FOUND:
                return mine
            lines = solve.give_lines(school, g, [at for at, v in x.items() if s.value(v)], ())
            self.known[known] = [(g.id, line, day, start, school.lines[line]["minutes"]) for line, day, start in lines]
            return self.known[known]

        def _fill(self, shared, values):
            sessions, unfit = super()._fill(shared, values)
            return sessions and self.better(sessions, self.end), unfit

        def _begin(self):
            best = super()._begin()
            if best and way != "both":  # there the start has the order already
                (rules, _, days), old, _ = best
                sessions = self.better(old, self.end)
                rules += self.lost(sessions) - self.lost(old)  # no shared teacher moved, so their part stays
                self.report("better", rules, sessions=sessions)
                best = (rules, 0, days), sessions, []
            return best

        def lost(self, sessions):
            found = 0
            for g in self.school.groups:
                week = [[[{"line_id": line, "day_id": day, "start": start} for start, line in sorted(
                    (start, line) for of, line, d, start, _ in sessions if of == g.id and d == day) if a <= start < b]
                    for a, b in some.values()] for day, some in g.periods().items()]
                found += sum(1 for r in g.rules for _ in check.TYPES[r.type](r, week))
            return found

    return Run


# Measuring.

def starting_school(folder):
    """The starting values, which have the rules of the inspector, with rooms and teachers."""
    os.environ["ECOLE_DATA"] = folder
    con = db.connect()
    assign.assign(con, save=True)
    return con


def week_of(group, sessions):
    return [[[line for start, line in sorted((start, line) for of, line, d, start, _ in sessions if of == group.id and d == day)
              if a <= start < b] for a, b in some.values()] for day, some in group.periods().items()]


def run(way, mode, seed, file, seconds=60, threads=2):
    with tempfile.TemporaryDirectory() as folder, closing(starting_school(folder)) as con:
        data = generate.read(con)
        orders = examples(data, mode)
        Run = with_order(way, dict(orders)) if way != "today" else solve.Run
        began, history = time.monotonic(), []

        def report(phase, best, sessions=None, **more):
            if sessions:
                history.append((round(time.monotonic() - began, 1), sessions))

        it, stopped, sessions = Run(data, seconds, threads, seed, report), "", None
        try:
            sessions, _ = it.timetable()
        except solve.Stopped as error:
            stopped = f"{error.reason}: {error}"
        took = round(time.monotonic() - began, 1)
        memory = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
        level = {g["id"]: g["level_id"] for g in data["groups"]}

        def out(sessions):
            return {g.title: judge(orders[level[g.id]], week_of(g, sessions))[1] for g in it.school.groups}

        got = {"way": way, "mode": mode, "seed": seed, "seconds": took, "memory": memory, "stopped": stopped, "proven": it.proven}
        if sessions:
            got["first"] = history[0][0]
            got["out"] = [(t, sum(out(some).values())) for t, some in history]
            generate.save(con, data, sessions)  # refuses a broken strict rule
            broken = check.check(con)
            got |= {"broken": sum(out(sessions).values()), "where": {k: n for k, n in out(sessions).items() if n},
                    "strict": sum(b.mode == "strict" for b in broken), "preferred": sum(b.mode == "preferred" for b in broken),
                    "of": Counter(b.rule for b in broken), "empty": sum(n for _, n in check.empty_time(con)), "sessions": sessions}
    with open(file, "a", encoding="utf-8") as f:
        f.write(json.dumps(got, ensure_ascii=False) + "\n")
    print({k: v for k, v in got.items() if k != "sessions"}, flush=True)


def alone(mode=""):
    """The fewest preferred rules that each kind of group must lose when there are no other groups. mode: of the order, or none."""
    with tempfile.TemporaryDirectory() as folder, closing(starting_school(folder)) as con:
        data = generate.read(con)
        shift = {s["id"]: s["name"] for s in con.execute("SELECT * FROM shifts")}
    if mode:
        with_order("named", examples(data, mode))
    of, seen, school = {g["id"]: (g["level_id"], g["shift_id"]) for g in data["groups"]}, set(), solve.School(data)
    for g in school.groups:
        if of[g.id] in seen:  # the same lines, times and rules
            continue
        seen.add(of[g.id])
        cost = []
        m, x = solve.group_model(school, g, cost=cost)
        m.minimize(total(cost))
        s = cp_model.CpSolver()
        s.parameters.num_workers, s.parameters.max_time_in_seconds = 2, 10
        status = s.solve(m)
        n = f"{s.objective_value:.0f}{'' if status == cp_model.OPTIMAL else ' or fewer'}" if status in solve.FOUND else s.status_name(status)
        print(mode or "no order", g.title, shift[of[g.id][1]], n, sep=" | ", flush=True)


# Tests.

def test():
    A, B, C, D, o = "ABCDo"
    two = Order("preferred", (Counter({A: 1}), Counter({B: 1})), (ANY,))

    def out(arrow, *days, order=two):
        """days: for each day its periods, | between them."""
        return judge(order._replace(arrows=(arrow,) * (len(order.boxes) - 1)), [[some.split() for some in day.split("|")] for day in days])[1]

    assert out(ANY, "A o | B") == out(ANY, "A", "o", "B") == 0 and out(ANY, "B o", "A") == 1
    assert out(DAY, "A o | B") == 0 and out(DAY, "A o", "B") == 1
    assert out(NEXT, "o A B") == 0 and out(NEXT, "A o B") == out(NEXT, "A | B") == out(NEXT, "B A") == 1
    four = Order("preferred", (Counter({A: 1, B: 1}), Counter({C: 1}), Counter({D: 2}), Counter({D: 1, A: 1})), ())
    assert out(ANY, "B A", "C D", "D", "A D", order=four) == 0  # nobody asks which D is which
    assert out(ANY, "C B A", "D D", "A D", order=four) == 1  # only C is wrong, not the two before it
    assert out(ANY, "B C", "D D", "A D A", order=four) == 1  # A came at the end of the week: one, not five
    assert out(ANY, "D A B", "C D", "D A", order=four) == 1  # 3 of the 4 cards of D and A are after C
    three = Order("preferred", (Counter({A: 1}), Counter({B: 1}), Counter({C: 1})), ())
    assert out(NEXT, "A o B o C", order=three) == 1  # without B, both arrows have nothing to say
    assert out(DAY, "A", "B C", order=three) == 1 and out(DAY, "A", "B", "C", order=three) == 1
    free = Order("preferred", (Counter({A: 1}), Counter({B: 1})), ())
    assert out(NEXT, "A", "A B", order=free) == 0  # A has a free session: the better one is in the box
    print("examples of sprint/rules.md: right")

    dice, done = random.Random(1), Counter()
    block = solve.Block
    blocks = [block(1, 1, 0, 30), block(1, 1, 40, 60), block(1, 2, 90, 120), block(2, 1, 0, 60), block(3, 1, 0, 30), block(3, 2, 60, 90)]
    subject = {"max_per_day": 9}
    for _ in range(600):
        lengths = {line: dice.choice((10, 20)) for line in range(1, 6)}
        count = Counter()
        while (left := 200 - sum(lengths[n] * c for n, c in count.items())) > 0:
            fits = [n for n in lengths if lengths[n] <= left]
            if not fits:
                break
            count[dice.choice(fits)] += 1
        if left:
            continue
        cards = [n for n, c in count.items() if n < 5 for _ in range(c) if dice.random() < 0.8]
        boxes = [Counter() for _ in range(dice.randint(1, 5))]
        for n in cards:
            dice.choice(boxes)[n] += 1
        boxes = [box for box in boxes if box]
        order = Order("", tuple(boxes), tuple(dice.choice((ANY, DAY, NEXT)) for _ in boxes[1:]))
        items = [solve.Item(n, subject | {"id": n}, lengths[n], c) for n, c in count.items()]

        def model(mode):
            m, cost = cp_model.CpModel(), []
            x = solve.place(m, blocks, items, 10, lambda *_: False)
            add_order(m, order._replace(mode=mode), blocks, lambda n: n, x, lengths, cost)
            m.minimize(total(cost))
            return m, x

        def broken(chosen):
            week = [[[line for (line, day, start) in sorted(chosen, key=lambda at: at[2]) if day == d and any(
                b.start <= start < b.end for b in blocks if (b.day, b.period) == (d, p))]
                for p in sorted({b.period for b in blocks if b.day == d})] for d in (1, 2, 3)]
            return judge(order, week)[1]

        s = cp_model.CpSolver()
        s.parameters.num_workers, s.parameters.max_time_in_seconds = 2, 20
        free = cp_model.CpModel()
        y = solve.place(free, blocks, items, 10, lambda *_: False)
        # Near the order, else nearly every timetable breaks a strict one: a hint of the best one, and some noise.
        if s.solve(free) == cp_model.INFEASIBLE:
            continue  # these lengths do not fill the blocks
        m, x = model("preferred")
        assert s.solve(m) == cp_model.OPTIMAL
        best = {at for at, v in x.items() if s.value(v)}
        assert broken(best) == s.objective_value, (order, best)
        free.maximize(total([dice.randint(0, 9) * v + dice.choice((0, 9)) * (at in best) * v for at, v in y.items()]))
        assert s.solve(free) in solve.FOUND
        chosen = {at for at, v in y.items() if s.value(v)}
        for some, n in (best, broken(best)), (chosen, broken(chosen)):
            for mode in "preferred", "strict":
                m, x = model(mode)
                for at, v in x.items():
                    m.add(v == (at in some))
                status = s.solve(m)
                assert (status == cp_model.INFEASIBLE) == (mode == "strict" and n > 0), (order, some, n)
                assert mode == "strict" or s.objective_value == n, (order, some, n, s.objective_value)
            done["kept" if not n else "broken"] += 1
    print("random groups, model and judge agree:", dict(done))


if __name__ == "__main__":
    what, *rest = sys.argv[1:] or ["test"]
    if what == "run":
        run(rest[0], rest[1], int(rest[2]), rest[3], *map(float, rest[4:]))
    else:
        {"test": test, "alone": alone}[what](*rest)
