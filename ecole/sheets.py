"""The page عرض وطباعة: the weekly sheet of every group and teacher, and who is in every room.

Everything comes in one answer, so that the next sheet opens at once.
"""
from collections import Counter, defaultdict
from contextlib import closing

from ecole import api, db, wording
from ecole.check import School, check, empty_minutes
from ecole.generate import OLD, sentence
from ecole.reasons import clock

NONE = "لا يوجد توقيت بعد. الحل: أنشئ التوقيت أولا."
FROM_TO = "من {start} إلى {end}"
NO_GROUP = "بدون فوج"
GENERAL = "التوقيت العام"
TEACHERS = "قائمة الأساتذة"
ON_A_PAGE = 36  # teachers


def answer():
    """problem: a sentence, or None
    broken: the rules of the school that are not kept: [{sentence, strict, session or None, teacher or None}]
    undo: whether there is a move to take back
    school: the texts of the header and the signatures
    lists: groups, teachers, rooms, office: [{name: a level or a type, items: [{id, name, sheet}]}]

    The sheet of a group, and of a teacher with one group (see _week):
        group (its id), title, level, shift, teacher, usual, days, width, gaps, table, total
        own: only for a teacher: the hours that are not of other teachers
    The sheet of a shared teacher and of a room (see _clock):
        name, kind, hours, axis, days
        empty: only for a teacher with the rule no_holes: the time between his sessions
    The sheets of the director (office):
        name, days, groups: [{title, days: [[{time, name, teacher, color}]]}], only the sessions of shared teachers
        name, teachers: [{name, kind, groups, hours}]
    """
    with closing(db.connect()) as con:
        return _answer(con)


def best(generator):
    """The same with the best timetable so far of the search that goes on, and its number. over: there is none."""
    copy = generator.best_copy()
    if not copy:
        return {"over": True}
    with closing(copy[0]) as con:
        return _answer(con) | {"since": [], "undo": False, "number": copy[1]}


def _answer(con):
    def rows(sql):
        return [dict(row) for row in con.execute(sql)]

    days = rows("SELECT id, name FROM days WHERE active ORDER BY pos, id")
    active = {day["id"] for day in days}
    blocks = defaultdict(list)  # (level, shift) -> its times
    for b in rows("SELECT * FROM blocks ORDER BY start"):
        if b["day_id"] in active:
            blocks[b["level_id"], b["shift_id"]].append(b)
    groups = rows("""SELECT g.*, l.name AS level, l.name || ' ' || g.name AS title, l.has_timetable,
                            s.name AS shift, r.name AS room
                     FROM groups g JOIN levels l ON l.id = g.level_id JOIN shifts s ON s.id = g.shift_id
                     LEFT JOIN rooms r ON r.id = g.room_id ORDER BY l.pos, g.id""")
    sessions = defaultdict(list)
    for s in rows("""SELECT s.id, s.locked, s.group_id, s.day_id, s.start, s.minutes, s.start + s.minutes AS end, n.subject_id,
                            CASE n.label WHEN '' THEN j.name ELSE n.label END AS name, j.color, j.kind_id
                     FROM sessions s JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id
                     ORDER BY s.start, s.id"""):
        if s["day_id"] in active:
            sessions[s["group_id"]].append(s)
    subjects = rows("SELECT id, name, color, kind_id FROM subjects ORDER BY id")
    teachers = rows("""SELECT t.*, k.name AS kind, k.homeroom, k.free_day, k.free_afternoon, k.no_holes FROM teachers t
                       JOIN kinds k ON k.id = t.kind_id ORDER BY k.homeroom, k.id, t.id""")
    teacher_of = {(k["group_id"], k["kind_id"]): k["teacher_id"] for k in rows("SELECT * FROM links")}
    with_sheet = [g for g in groups if g["has_timetable"]]

    def of_group(group, teacher=None):
        """teacher: for this one, the sessions of the others are marked."""
        names = [t["name"] for t in teachers if t["homeroom"] and teacher_of.get((group["id"], t["kind_id"])) == t["id"]]
        mine = sessions[group["id"]]
        sheet = {
            "group": group["id"], "title": wording.of_name(group["title"]), "level": group["level"], "shift": group["shift"],
            "teacher": teacher["name"] if teacher else "، ".join(names),
            **_week(days, blocks[group["level_id"], group["shift_id"]], mine, teacher and teacher["kind_id"]),
            "table": [{"name": j["name"], "color": j["color"], "other": bool(teacher) and j["kind_id"] != teacher["kind_id"],
                       **_total(s for s in mine if s["subject_id"] == j["id"])}
                      for j in subjects if any(s["subject_id"] == j["id"] for s in mine)],
            "total": _total(mine),
        }
        if teacher:
            sheet["own"] = _total(s for s in mine if s["kind_id"] == teacher["kind_id"])["hours"]
        return sheet

    times = [b for some in blocks.values() for b in some] + [s for some in sessions.values() for s in some]
    axis = [min((t["start"] for t in times), default=0) // 60 * 60, -(max((t["end"] for t in times), default=60) // -60) * 60]

    noon = School(con).noon

    def of_shared(teacher):
        """None for a teacher without sessions."""
        mine = [(g, s) for g in with_sheet for s in sessions[g["id"]]
                if teacher_of.get((g["id"], s["kind_id"])) == teacher["id"]]
        if not mine:
            return None
        several = len({s["name"] for _, s in mine}) > 1
        cells = [_cell(s, [g["title"], *([s["name"]] if several else []), g["room"] or ""], s["color"])
                 | {"id": s["id"], "locked": bool(s["locked"])} for g, s in mine]
        busy = {s["day_id"] for _, s in mine}
        free = set()
        if teacher["free_day"] != "off":
            # Without a chosen day the solver only leaves one empty: it is seen from the sessions.
            free = ({teacher["free_day_id"]} if teacher["free_day_id"] else active) - busy
        empty = empty_minutes(((s["day_id"], s["start"], s["end"], "") for _, s in mine), noon)
        return {"name": teacher["name"], "kind": teacher["kind"], "hours": _total(s for _, s in mine)["hours"],
                "empty": api.hours(empty) if teacher["no_holes"] != "off" else None,
                **_clock(days, axis, cells, free)}

    def of_room(room):
        cells = [_cell(p, [g["title"], g["shift"]], "#ffffff") for g in groups if g["room_id"] == room["id"]
                 for p in _periods(blocks[g["level_id"], g["shift_id"]])]
        return {"name": room["name"], "kind": "" if cells else NO_GROUP, "hours": None, **_clock(days, axis, cells, set())}

    def general():
        name_of = {t["id"]: t["name"] for t in teachers}
        shared = {t["kind_id"] for t in teachers if not t["homeroom"]}
        return {"name": GENERAL, "days": [day["name"] for day in days], "groups": [
            {"title": g["title"], "days": [
                [{"time": f"{clock(s['start'])} - {clock(s['end'])}", "name": s["name"], "color": s["color"],
                  "teacher": name_of.get(teacher_of.get((g["id"], s["kind_id"])), "")}
                 for s in sessions[g["id"]] if s["day_id"] == day["id"] and s["kind_id"] in shared]
                for day in days]} for g in with_sheet]}

    def of_teachers():
        """One page, or more when there are many teachers."""
        found = []
        for t in teachers:
            his, minutes = defaultdict(list), 0  # level -> its groups
            for g in groups:
                if teacher_of.get((g["id"], t["kind_id"])) == t["id"]:
                    his[g["level"]].append(g["name"])
                    minutes += sum(s["minutes"] for s in sessions[g["id"]] if s["kind_id"] == t["kind_id"])
            found.append({"name": t["name"], "kind": t["kind"],
                          "hours": api.hours(minutes) if minutes or not his else "",  # unknown for preschool
                          "groups": "، ".join(f"{level} {' '.join(names)}" for level, names in his.items()) or NO_GROUP})
        pages = [found[at:at + ON_A_PAGE] for at in range(0, len(found), ON_A_PAGE)]
        return [{"name": f"{TEACHERS} {n}" if len(pages) > 1 else TEACHERS, "teachers": page}
                for n, page in enumerate(pages, 1)]

    lists = {
        "groups": [(g["level"], g["id"], g["name"], of_group(g)) for g in with_sheet],
        "teachers": [],
        "rooms": [("", room["id"], room["name"], of_room(room)) for room in rows("SELECT id, name FROM rooms ORDER BY id")],
        "office": [("", n, sheet["name"], sheet) for n, sheet in enumerate([general(), *of_teachers()])],
    }
    for t in teachers:
        if not t["homeroom"]:
            lists["teachers"].append((t["kind"], t["id"], t["name"], of_shared(t)))
            continue
        his = [g for g in with_sheet if teacher_of.get((g["id"], t["kind_id"])) == t["id"]]
        for g in his:
            name = t["name"] if len(his) == 1 else f"{t['name']} ({g['title']})"
            lists["teachers"].append((t["kind"], t["id"], name, of_group(g, t)))

    session_at = {(g["title"], s["day_id"], s["start"]): s["id"] for g in with_sheet for s in sessions[g["id"]]}
    day_ids = {day["name"]: day["id"] for day in days}
    # shortcut: two teachers with one name both lead to the first, until the checker gives ids
    teacher_ids = {t["name"]: t["id"] for t in reversed(teachers)}
    problem, broken = None, check(con)
    if not any(sessions[g["id"]] for g in with_sheet):
        problem = NONE
    elif not api.only_school_rules(broken):
        problem = OLD
    return {"problem": problem, "made": problem != NONE,
            "broken": [] if problem else [
                {"sentence": sentence(b), "strict": b.mode == "strict",
                 "session": session_at.get((b.group, day_ids.get(b.day), b.start)),
                 "teacher": teacher_ids.get(b.teacher) if b.rule in ("free_day", "free_afternoon") else None}
                for b in sorted(broken, key=lambda b: b.mode != "strict")],
            "undo": con.execute("SELECT 1 FROM moves").fetchone() is not None,
            "school": {row["key"]: row["value"] for row in rows("SELECT * FROM school")},
            "lists": {key: _by_head(some) for key, some in lists.items()}}


def _by_head(some):
    found = {}
    for head, id, name, sheet in some:
        if sheet:
            found.setdefault(head, []).append({"id": id, "name": name, "sheet": sheet})
    return [{"name": head, "items": items} for head, items in found.items()]


def _total(sessions):
    minutes = [s["minutes"] for s in sessions]
    return {"count": len(minutes), "minutes": sum(minutes), "hours": api.hours(sum(minutes))}


def _periods(blocks):
    """From the first to the last minute of each period of each day, with the breaks inside."""
    found = {}
    for b in blocks:
        p = found.setdefault((b["day_id"], b["period"]), {"day_id": b["day_id"], "start": b["start"], "end": b["end"]})
        p["start"], p["end"] = min(p["start"], b["start"]), max(p["end"], b["end"])
    return [{**p, "minutes": p["end"] - p["start"]} for p in sorted(found.values(), key=lambda p: p["start"])]


def _week(days, blocks, sessions, kind):
    """The days of a group as pieces side by side, as on the sheets of the school.

    A piece has its minutes and a type: session, break, empty (study time without a session), or gap: the time
    between two periods, which is not drawn to scale. width: the minutes of the longest day; gaps: the most in a day.
    usual: the periods of most days. band: the times of a day that has others, else None.
    """
    of_day = {day["id"]: [b for b in blocks if b["day_id"] == day["id"]] for day in days}
    times = {day: tuple((b["period"], b["start"], b["end"]) for b in some) for day, some in of_day.items()}
    usual = Counter(t for t in times.values() if t).most_common(1)
    usual_day = next((day for day in times if usual and times[day] == usual[0][0]), None)

    def periods(day):
        return [FROM_TO.format(start=clock(p["start"]), end=clock(p["end"])) for p in _periods(of_day.get(day, []))]

    found = []
    for day in days:
        id = day["id"]
        pieces = _pieces(of_day[id], [s for s in sessions if s["day_id"] == id], kind)
        found.append({"id": id, "name": day["name"], "pieces": pieces,
                      "band": " و".join(periods(id)) if times[id] and times[id] != times[usual_day] else None})
    return {
        "days": found,
        "usual": [{"text": text, "minutes": p["minutes"]}
                  for text, p in zip(periods(usual_day), _periods(of_day.get(usual_day, [])))],
        "width": max((sum(p["minutes"] for p in day["pieces"] if p["type"] != "gap") for day in found), default=0),
        "gaps": max((sum(p["type"] == "gap" for p in day["pieces"]) for day in found), default=0),
    }


def _pieces(blocks, sessions, kind):
    parts = [(s["start"], s["end"], s) for s in sessions]
    for b in blocks:
        free_from = b["start"]
        for s in sessions:
            if s["end"] > b["start"] and s["start"] < b["end"]:
                if s["start"] > free_from:
                    parts.append((free_from, s["start"], None))
                free_from = max(free_from, s["end"])
        if free_from < b["end"]:
            parts.append((free_from, b["end"], None))

    def period(start):
        return next((b["period"] for b in blocks if b["start"] <= start < b["end"]), None)

    pieces, before = [], None
    for start, end, s in sorted(parts, key=lambda part: part[:2]):
        if before and before[1] < start:
            same = period(before[0]) is not None and period(before[0]) == period(start)
            pieces.append({"type": "break" if same else "gap", "minutes": start - before[1]})
        piece = {"type": "session" if s else "empty", "minutes": end - start}
        if s:
            piece |= {"id": s["id"], "locked": bool(s["locked"]), "start": start, "name": s["name"], "length": api.hours(s["minutes"]), "color": s["color"],
                      "other": kind is not None and s["kind_id"] != kind}
        pieces.append(piece)
        before = start, end
    return pieces


def _cell(time, texts, color):
    return {"day_id": time["day_id"], "start": time["start"], "minutes": time["minutes"], "color": color,
            "time": f"{clock(time['start'])} - {clock(time['end'])}", "texts": texts}


def _clock(days, axis, cells, free):
    """The days along the clock, from axis[0] to axis[1]: what is empty is free time."""
    return {"axis": axis, "hours_shown": [{"start": t, "text": clock(t)} for t in range(axis[0], axis[1] + 1, 60)],
            "days": [{"id": day["id"], "name": day["name"], "free": day["id"] in free,
                      "cells": sorted((c for c in cells if c["day_id"] == day["id"]), key=lambda c: c["start"])}
                     for day in days]}
