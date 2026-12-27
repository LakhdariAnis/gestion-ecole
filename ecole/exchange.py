"""Two teachers of one type exchange groups: what that breaks, before anything is saved, and the smallest repair.

The sessions keep their places, only their teacher changes. So the checks of one teacher in ecole/check.py are enough:
an exchange is judged by what they say after it and did not say before. The repair is a run of ecole/generate.py with
the new teachers, which saves nothing before he accepts.
"""
import json
import sqlite3
from collections import Counter
from contextlib import closing

from ecole import api, db
from ecole.check import SCHOOL_RULES, Broken, School, check, check_teacher, empty_minutes, uses_of_teachers
from ecole.generate import MORE_EMPTY, Stopped, remember, sentence
from ecole.reasons import clock

CLASH = "{teacher}: {groups} في نفس الوقت، يوم {day} على {time}."
OTHER_KIND = "{a} و{b} ليسا من نفس النوع. الحل: اختر أستاذين من نفس النوع."
NO_GROUPS = "لم تختر أي فوج. الحل: اختر فوجا واحدا على الأقل."
CHANGED = "تغيرت معلومات المدرسة أو التوقيت بعد هذا التصحيح، فلم يحفظ شيء. الحل: اطلب التبديل من جديد."
NOTHING = "لا يوجد تبديل يمكن التراجع عنه."
MOVED_SINCE = "نقلت حصصا بعد هذا التبديل. الحل: تراجع عن النقل أولا في صفحة «عرض وطباعة»."
NOT_BACK = "لا يمكن التراجع عن هذا التبديل، لأن الأساتذة أو معلومات المدرسة تغيرت بعده. الحل: اختر الأساتذة من جديد."
LOCKED = "ثبّت حصصا بعد هذا التبديل. الحل: ألغ تثبيتها أولا، ثم تراجع."


def answer(method, parts, body, generator):
    """GET: {undo, and the state of the repair: see Generator.repair()}. All others are POST.

    body of look, "" and repair: teachers: [a, b], groups: [[the groups that a gives], [the groups that b gives]].
    look: judge() of it. "": save it. repair: start the run. longer: the last run again, with more time.
    enough: stop with the best so far. accept: save the repair. cancel: stop the run, or forget its result.
    undo: take the last exchange back, also a repaired one."""
    if (method, parts) == ("GET", []):
        with closing(db.connect()) as con:
            return {"undo": _last(con) is not None} | generator.repair()
    if method != "POST" or len(parts) > 1:
        raise api.Refused(404, api.UNKNOWN)
    action = parts[0] if parts else ""
    if action == "look":
        with closing(db.connect()) as con:
            return judge(School(con), *read(con, body))
    if action == "cancel":
        generator.forget()
    elif action == "enough":
        generator.stop(cancel=False)
    elif action in ("", "undo"):
        with closing(db.connect()) as con:
            return api.run(save if action == "" else undo, con, body, True)
    elif action == "repair":
        with closing(db.connect()) as con:
            teachers, gives = read(con, body)
            if judge(School(con), teachers, gives)["grade"] != "clash":  # not what the page shows
                raise api.Refused(409, api.STALE)
        generator.start(sure=True, change=lambda con: put(con, teachers, gives, whole=True), hold=True)
    elif action == "longer":
        generator.start(sure=True, longer=True, hold=True)
    elif action == "accept":
        try:
            generator.accept()
        except Stopped as stopped:
            raise api.Refused(409, CHANGED) from stopped
    else:
        raise api.Refused(404, api.UNKNOWN)
    return generator.repair()


def read(con, body):
    """The two teachers, and {group: the teacher who gets it}."""
    if not isinstance(body, dict) or body.keys() != {"teachers", "groups"} or not all(
            isinstance(value, list) and len(value) == 2 for value in body.values()):
        raise api.Refused(400, api.INCOMPLETE)
    (a, b), groups = body["teachers"], body["groups"]
    if not all(isinstance(some, list) for some in groups) or not all(
            type(id) is int and abs(id) < 2 ** 63 for id in [a, b, *groups[0], *groups[1]]) or a == b:
        raise api.Refused(400, api.INCOMPLETE)
    rows = {row["id"]: row for row in con.execute("SELECT * FROM teachers WHERE id IN (?, ?)", [a, b])}
    if len(rows) < 2:
        raise api.Refused(409, api.STALE)
    if rows[a]["kind_id"] != rows[b]["kind_id"]:
        raise api.Refused(409, OTHER_KIND.format(a=rows[a]["name"], b=rows[b]["name"]))
    if not groups[0] and not groups[1]:
        raise api.Refused(400, NO_GROUPS)
    for teacher, some in zip((a, b), groups):
        if not set(some) <= {id for id, in con.execute("SELECT group_id FROM links WHERE teacher_id = ?", [teacher])}:
            raise api.Refused(409, api.STALE)
    return (a, b), {id: b for id in groups[0]} | {id: a for id in groups[1]}


def judge(school, teachers, gives):
    """What the exchange breaks.

    grade: good; warning: a preferred rule is broken, or both together wait longer; clash: only with a repair
    reasons: sentences
    clashes: {teacher, groups: [title, title], day, start} for each double booking"""
    broken, empty = _look(school, teachers)
    old, kind = school.links, school.teachers[teachers[0]]["kind_id"]
    school.links = old | {(group, kind): teacher for group, teacher in gives.items()}
    try:
        after, waits = _look(school, teachers)
    finally:
        school.links = old
    new = list((Counter(after) - Counter(broken)).elements())
    strict = [b for b in new if b.mode == "strict"]
    twice = [b for b in strict if b.rule == "teacher_twice"]
    reasons = [CLASH.format(teacher=b.teacher, groups=b.group.replace(" + ", " و"), day=b.day, time=clock(b.start))
               for b in twice] + [sentence(b) for b in strict or new if b.rule != "teacher_twice"]
    # Only the sum counts: when all groups are exchanged, so is the empty time.
    if not strict and sum(waits.values()) > sum(empty.values()):
        reasons += [MORE_EMPTY.format(teacher=school.teachers[t]["name"], before=api.hours(empty[t]),
                                      after=api.hours(waits[t])) for t in teachers if waits[t] > empty[t]]
    return {"grade": "clash" if strict else "warning" if reasons else "good", "reasons": reasons,
            "clashes": [{"teacher": b.teacher, "groups": b.group.split(" + "), "day": b.day, "start": b.start}
                        for b in twice]}


def _look(school, teachers):
    """The broken rules of the teachers, and {teacher: minutes of empty time}, 0 without this rule."""
    work = {t: [] for t in teachers}
    for id, group in school.groups.items():
        if group["has_timetable"]:
            for teacher, use in uses_of_teachers(school, group, school.sessions[id]):
                if teacher in work:
                    work[teacher].append(use)
    return ([b for t in teachers for b in check_teacher(school, school.teachers[t], work[t])],
            {t: empty_minutes(work[t], school.noon) if school.teachers[t]["no_holes"] != "off" else 0 for t in teachers})


def save(con, body, sure):
    """An exchange without a clash. It is judged again, in this transaction."""
    teachers, gives = read(con, body)
    judged = judge(School(con), teachers, gives)
    if judged["grade"] == "clash":
        raise api.Refused(409, " ".join(judged["reasons"]))
    remember(con, put(con, teachers, gives))
    return judged


def put(con, teachers, gives, whole=False):
    """Change the links: he chose these teachers, so they are fixed. Returns what undo() needs, see the table moves.

    whole: also all sessions, because a repair moves them."""
    kind = con.execute("SELECT kind_id FROM teachers WHERE id = ?", [teachers[0]]).fetchone()[0]
    before = {"links": [], "wrong": [b for b in check(con) if b.rule not in SCHOOL_RULES], "tables": {}}
    for group, teacher in gives.items():
        old = con.execute("SELECT teacher_id, fixed FROM links WHERE group_id = ? AND kind_id = ?", [group, kind]).fetchone()
        before["links"].append([group, kind, *old, teacher])
        con.execute("UPDATE links SET teacher_id = ?, fixed = 1 WHERE group_id = ? AND kind_id = ?", [teacher, group, kind])
    if whole:  # a line without a level is gone with the next timetable, see schema.sql
        before["tables"] = {table: [dict(row) for row in con.execute(f"SELECT * FROM {table} WHERE {where}")]
                            for table, where in (("lines", "level_id IS NULL"), ("sessions", "1"))}
    return before


def _last(con):
    """What the last change by hand was, if it was an exchange."""
    row = con.execute("SELECT before FROM moves ORDER BY id DESC LIMIT 1").fetchone()
    before = row and json.loads(row["before"])
    return before if isinstance(before, dict) else None


def undo(con, body, sure):
    """Take back the last exchange, and say which sessions went back to another place.

    The rules of the school do not matter: it was like this before. But nothing new may be wrong."""
    before = _last(con)
    if not before:
        raise api.Refused(409, MOVED_SINCE if con.execute("SELECT 1 FROM moves").fetchone() else NOTHING)
    last, now = con.execute("SELECT max(id) FROM moves").fetchone()[0], Counter(check(con))
    went = []
    try:
        for group, kind, teacher, fixed, given in before["links"]:
            if not con.execute("""UPDATE links SET teacher_id = ?, fixed = ? WHERE group_id = ? AND kind_id = ?
                                  AND teacher_id = ?""", [teacher, fixed, group, kind, given]).rowcount:
                raise api.Refused(409, NOT_BACK)
        if before["tables"]:
            went = _sessions_back(con, before["tables"])
    except sqlite3.IntegrityError as error:  # a teacher, a session of the week or a day is gone
        raise api.Refused(409, NOT_BACK) from error
    known = Counter(Broken(*b) for b in before["wrong"])
    if any(b.rule not in SCHOOL_RULES for b in Counter(check(con)) - now - known):
        raise api.Refused(409, NOT_BACK)
    con.execute("DELETE FROM moves WHERE id = ?", [last])
    return {"sessions": went, "exchange": True}


def _sessions_back(con, tables):
    def place(s):
        return s["group_id"], s["line_id"], s["day_id"], s["start"]

    now = {place(s): s["locked"] for s in con.execute("SELECT * FROM sessions")}
    old = {place(s) for s in tables["sessions"]}
    if any(locked and at not in old for at, locked in now.items()):
        raise api.Refused(409, LOCKED)
    db.copy("previous")  # as in ecole/copies.py: the repaired timetable stays in a copy
    con.execute("DELETE FROM sessions")
    # A locked session did not move, so what is locked now is right.
    rows = {"lines": tables["lines"], "sessions": [s | {"locked": now.get(place(s), 0)} for s in tables["sessions"]]}
    for table, some in rows.items():
        for row in some:
            con.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", [*row.values()])
    return [s["id"] for s in tables["sessions"] if place(s) not in now]
