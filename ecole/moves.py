"""Moves by hand: where a session can go, what changes places with it, and what that breaks.

A day of a group has no empty time, so a move is a swap with one session or some neighbours of the same length,
or a new order inside one block. The rules are those of ecole/check.py: a place is judged by what the checker says
about the timetable after the move and did not say before.
"""
import json
from collections import Counter, defaultdict
from contextlib import closing

from ecole import api, db, exchange
from ecole.check import School, check_group, check_teacher, empty_minutes, longest_day, uses_of_teachers
from ecole.generate import AND_RULE, KEPT, MORE_EMPTY, OLD, remember, sentence
from ecole.reasons import clock

# What a move can never do, also when he insists. The other strict rules are rules of the school.
NEVER = {"teacher_twice", "group_twice", "outside", "empty", "length", "count"}

TWICE = "{teacher} مع {group} في هذا الوقت (يوم {day} على {time})."
LONGEST = "{teacher}: يزيد عمله في أطول يوم من {before} إلى {after}."
LOCKED = "هذه الحصة مثبتة في مكانها. الحل: ألغ تثبيتها أولا."
OTHER_LOCKED = "حصة «{name}» يوم {day} على {time} مثبتة في مكانها. الحل: ألغ تثبيتها أولا."
SAME = "هنا نفس الحصة، فلا يتغير شيء."
LENGTH = "مدة هذه الحصة {minutes}، ومدة الحصة التي اخترتها {wanted}، فلا يمكن التبديل بينهما."
FORCE = "هذا النقل يخالف قواعد المدرسة:\n{reasons}\nهل تريد النقل رغم ذلك؟"
NOTHING = "لا يوجد نقل يمكن التراجع عنه."
NOT_BACK = "لا يمكن التراجع عن هذا النقل الآن. {reasons}"


def answer(method, parts, body=None, sure=False):
    """GET <id of a session>: its places. POST: do a move. POST undo, POST lock."""
    with closing(db.connect()) as con:
        if method == "GET" and len(parts) == 1 and parts[0].isdecimal():
            return places(School(con), int(parts[0]))
        action = {(): move, ("undo",): undo, ("lock",): lock}.get(tuple(parts))
        if method != "POST" or not action:
            raise api.Refused(404, api.UNKNOWN)
        return api.run(action, con, body, sure) or {}


def places(school, session):
    """Every place of the week of the group, for one session. One row for each place:

    day_id, start: where the session would be
    with: the ids of the other sessions that would move
    grade: good; warning: a preferred rule is broken, or a teacher waits longer or has a longer day; no: not possible
    force: a 'no' that he may still do, after a question
    reasons: sentences
    on: the ids of the sessions that show this place: each other session of the group shows exactly one
    to: {id: (day, start)} of all sessions that would move"""
    group, chosen = _find(school, session)
    mine = school.sessions[group["id"]]
    judge = _judge(school, group)
    best = {}
    for to in _options(school.blocks[group["id"]], mine, chosen):
        place = {"day_id": to[session][0], "start": to[session][1], "with": sorted(to.keys() - {session}),
                 **judge(to, chosen), "to": to}
        # Two ways to the same place: the better one, and a swap before a new order.
        rank = ("good", "warning", "no").index(place["grade"]), not place["force"]
        at = to[session]
        if at not in best or rank < best[at][0]:
            best[at] = rank, place
    found = [place for _, place in best.values()]
    reached = {id for place in found for id in place["with"]}
    for s in mine:
        if s["id"] not in reached and s["id"] != session:
            found.append({"day_id": s["day_id"], "start": s["start"], "with": [s["id"]], "grade": "no", "force": False,
                          "reasons": [LENGTH.format(minutes=api.hours(s["minutes"]), wanted=api.hours(chosen["minutes"]))],
                          "to": {}})
    _show_on(found, mine, chosen)
    order = list(school.days)
    return sorted(found, key=lambda p: (order.index(p["day_id"]), p["start"]))


def _show_on(found, mine, chosen):
    """Places of different lengths overlap, but he clicks a session: the one where the chosen session would begin,
    or end when it goes later in its day, because then the others move up."""
    of = {}
    for place in found:
        day, start = place["day_id"], place["start"]
        later = place["to"] and day == chosen["day_id"] and start > chosen["start"]
        edge, at = ("end", start + chosen["minutes"]) if later else ("start", start)
        of[next(s["id"] for s in mine if s["day_id"] == day and s[edge] == at)] = place
        place["on"] = []
    for s in mine:
        if s is not chosen:
            place = of.get(s["id"]) or min((p for p in found if s["id"] in p["with"]),
                                           key=lambda p: ("good", "warning", "no").index(p["grade"]))
            place["on"].append(s["id"])


def _find(school, session):
    """The group and the session. Refused when the times of the group are not exactly full: then nothing can change places."""
    for id, some in school.sessions.items():
        for s in some:
            if s["id"] == session:
                group = school.groups[id]
                if not group["has_timetable"] or any(b.rule in NEVER - {"length", "count"}
                                                     for b in check_group(school, group, some)):
                    raise api.Refused(409, OLD)
                return group, s
    raise api.Refused(404, api.GONE)


def _options(blocks, mine, chosen):
    """The moves of a session, each as {id: (day, start)} of all sessions that change their place."""
    for day, some in blocks.items():
        for block in some:
            row = [s for s in mine if s["day_id"] == day and block["start"] <= s["start"] < block["end"]]
            for i, first in enumerate(row):
                minutes = 0
                for j in range(i, len(row)):
                    minutes += row[j]["minutes"]
                    if row[j] is chosen or minutes >= chosen["minutes"]:
                        break
                if row[j] is not chosen and minutes == chosen["minutes"]:
                    shift = chosen["start"] - first["start"]
                    yield {chosen["id"]: (day, first["start"])} | {
                        s["id"]: (chosen["day_id"], s["start"] + shift) for s in row[i:j + 1]}
            if chosen in row:
                others = [s for s in row if s is not chosen]
                for i in range(len(row)):
                    at, to = block["start"], {}
                    for s in others[:i] + [chosen] + others[i:]:
                        if s["start"] != at:
                            to[s["id"]] = day, at
                        at += s["minutes"]
                    if chosen["id"] in to:
                        yield to


def _judge(school, group):
    """A function that says what a move breaks: {grade, force, reasons}."""
    mine = school.sessions[group["id"]]
    others = defaultdict(list)  # teacher -> the work in the other groups
    for other in school.groups.values():
        if other["has_timetable"] and other is not group:
            for teacher, use in uses_of_teachers(school, other, school.sessions[other["id"]]):
                others[teacher].append(use)

    def look(sessions, teachers):
        """The broken rules, and {teacher: (minutes of empty time, of the longest day)} for those with the rule no_holes."""
        work = defaultdict(list)
        for teacher, use in uses_of_teachers(school, group, sessions):
            work[teacher].append(use)
        return check_group(school, group, sessions) + [
            b for t in teachers for b in check_teacher(school, school.teachers[t], others[t] + work[t])], {
            t: (empty_minutes(others[t] + work[t], school.noon), longest_day(others[t] + work[t])) for t in teachers if school.teachers[t]["no_holes"] != "off"}

    broken, empty = look(mine, {teacher for teacher, _ in uses_of_teachers(school, group, mine)})
    before = Counter(broken)

    def judge(to, chosen=None):
        """chosen: the session that he clicked, for the words."""
        moved = [s for s in mine if s["id"] in to]
        reasons = [LOCKED if s is chosen else OTHER_LOCKED.format(
            name=_name(school, s), day=school.names[s["day_id"]], time=clock(s["start"])) for s in moved if s["locked"]]
        if reasons:
            return {"grade": "no", "force": False, "reasons": reasons}
        if Counter((s["line_id"], s["day_id"], s["start"]) for s in moved) == Counter(
                (s["line_id"], *to[s["id"]]) for s in moved):
            return {"grade": "no", "force": False, "reasons": [SAME]}
        after = _moved(mine, to)
        teachers = {school.teacher(group, s) for s in moved} - {None}
        broken, waits = look(after, teachers)
        new = list((Counter(broken) - before).keys())
        # Which sessions an order names depends on all others: new is one that moved, or one more than before.
        now, was = (Counter(b.row for b in some if b.rule == "order") for some in (broken, before.elements()))
        there = {(school.names[day], start) for day, start in to.values()}
        new = [b for b in new if b.rule != "order" or (b.day, b.start) in there or now[b.row] > was[b.row]]
        new.sort(key=lambda b: (b.rule not in NEVER, b.mode != "strict"))
        never = any(b.rule in NEVER for b in new)
        strict = any(b.mode == "strict" for b in new)
        more = [text.format(teacher=school.teachers[t]["name"], before=api.hours(was), after=api.hours(now))
                for t in sorted(waits) for text, was, now in zip((MORE_EMPTY, LONGEST), empty[t], waits[t]) if now > was]
        return {"grade": "no" if strict else "warning" if new or more else "good", "force": strict and not never,
                "reasons": list(dict.fromkeys(_reason(b, group) for b in new)) + more}

    return judge


def _moved(mine, to):
    after = []
    for s in mine:
        if s["id"] in to:
            day, start = to[s["id"]]
            s = s | {"day_id": day, "start": start, "end": start + s["minutes"]}
        after.append(s)
    return sorted(after, key=lambda s: (s["start"], s["id"]))


def _name(school, session):
    line = school.lines[session["line_id"]]
    return line["label"] or school.subjects[line["subject_id"]]["name"]


def _reason(broken, group):
    if broken.text:  # he sees the place: only the rule is new to him
        return AND_RULE.format(rule=broken.text).strip()
    if broken.rule != "teacher_twice":
        return sentence(broken)
    others = [title for title in broken.group.split(" + ") if title != group["title"]]
    return TWICE.format(teacher=broken.teacher, group="، ".join(others) or group["title"], day=broken.day,
                        time=clock(broken.start))


def move(con, body, sure):
    """body: session, day_id, start, with: a place as places() gave it. It is judged again, in this transaction."""
    if not isinstance(body, dict) or not body.keys() == {"session", "day_id", "start", "with"}:
        raise api.Refused(400, api.INCOMPLETE)
    session = body["session"]
    place = next((p for p in places(School(con), session)
                  if (p["day_id"], p["start"], p["with"]) == (body["day_id"], body["start"], body["with"])), None)
    if not place:  # the timetable is not the one that the page shows
        raise api.Refused(409, api.STALE)
    if place["grade"] == "no" and not place["force"]:
        raise api.Refused(409, " ".join(place["reasons"]))
    if place["force"] and not sure:
        raise api.Question(FORCE.format(reasons="\n".join(place["reasons"])))
    before = [[row["id"], row["day_id"], row["start"]] for row in con.execute("SELECT * FROM sessions ORDER BY id")
              if row["id"] in place["to"]]
    _put(con, [(id, *at) for id, at in place["to"].items()])
    remember(con, before)


def _put(con, rows):
    con.executemany("UPDATE sessions SET day_id = ?, start = ? WHERE id = ?", [(day, start, id) for id, day, start in rows])


def undo(con, body, sure):
    """Take back the last move or exchange of teachers, and say which sessions went back.
    The rules of the school do not matter: it was like this before."""
    last = con.execute("SELECT * FROM moves ORDER BY id DESC LIMIT 1").fetchone()
    if not last:
        raise api.Refused(409, NOTHING)
    rows = json.loads(last["before"])
    if isinstance(rows, dict):
        return exchange.undo(con, body, sure)
    school = School(con)
    group, _ = _find(school, rows[0][0])
    judged = _judge(school, group)({id: (day, start) for id, day, start in rows})
    if judged["grade"] == "no" and not judged["force"]:  # locked since, or a teacher has other groups now
        raise api.Refused(409, NOT_BACK.format(reasons=" ".join(judged["reasons"])))
    _put(con, rows)
    con.execute("DELETE FROM moves WHERE id = ?", [last["id"]])
    return {"sessions": [id for id, *_ in rows]}


def lock(con, body, sure):
    """body: locked, and session, or group, or group and day_id."""
    if not isinstance(body, dict) or not isinstance(body.get("locked"), bool):
        raise api.Refused(400, api.INCOMPLETE)
    where = {name: value for name, value in body.items() if name != "locked"}
    columns = {("session",): "id = ?", ("group",): "group_id = ?", ("day_id", "group"): "day_id = ? AND group_id = ?"}
    sql = columns.get(tuple(sorted(where)))
    if not sql or not all(type(value) is int for value in where.values()):
        raise api.Refused(400, api.INCOMPLETE)
    if not con.execute(f"UPDATE sessions SET locked = ? WHERE {sql}", [body["locked"], *(where[n] for n in sorted(where))]).rowcount:
        raise api.Refused(404, api.GONE)
