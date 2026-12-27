"""«مقارنة»: what is different between the timetable of now and a saved one, and which sheets are not the same.

Compared is what the sheets show, not the rows: a saved table keeps the content of its sheets, without the ids and
the locks. So a new name counts, and two equal sessions that changed places do not.
"""
import json
from collections import Counter, defaultdict
from contextlib import closing

from ecole import db, sheets
from ecole.reasons import clock

SAME = "لم يتغير شيء منذ حفظ «{name}»: كل الأوراق كما كانت."
NOT_KEPT = "لا يمكن مقارنة هذا الجدول: حُفظ قبل تحديث البرنامج. الحل: احفظ التوقيت الحالي باسم جديد، وقارن به لاحقا."
MOVED = "{name}: {old} ← {new}"
ADDED = "{name}: حصة جديدة {new}"
REMOVED = "{name}: حصة محذوفة {old}"
NEW_SHEET = "ورقة جديدة"
NO_SHEET = "فوج محذوف"
OTHER = "تغير شيء آخر في ورقته: اسم أو لون أو وقت."
NEW_NAME = "اسم جديد: {old} ← {new}"
NEW_TEACHER = "{group}، {kind}: {old} ← {new}"
NOBODY = "بدون أستاذ"
KINDS = ("groups", "teachers")


def _key(kind, item):
    """One sheet. A teacher with one group has a sheet for each of their groups. sheets.js builds the same key."""
    group = item["sheet"].get("group") if kind == "teachers" else None
    return f"{item['id']}-{group}" if group else str(item["id"])


def _sessions(sheet):
    """(day id, session) of a group sheet (pieces) or a shared teacher's sheet (cells)."""
    for day in sheet["days"]:
        for piece in day.get("pieces", day.get("cells")):
            if piece.get("type", "session") == "session":
                yield day["id"], piece


def _bare(session):
    return {key: value for key, value in session.items() if key not in ("id", "locked")}


def _content(sheet):
    """The sheet as it is printed."""
    found = {key: value for key, value in sheet.items() if key not in ("group", "empty")}  # empty: screen only
    found["days"] = [{**day, **{part: [_bare(p) for p in day[part]] for part in ("pieces", "cells") if part in day}}
                     for day in sheet["days"]]
    return json.loads(json.dumps(found))


def snapshot(answer):
    """What a saved table keeps, from the answer of ecole/sheets.py."""
    found = {kind: {_key(kind, item): _content(item["sheet"]) for head in answer["lists"][kind] for item in head["items"]}
             for kind in KINDS}
    found["school"] = {key: value for key, value in answer["school"].items() if key != "solver_seconds"}
    return found


def _changed(before, now, answer):
    """{groups: {key: [ids of the changed sessions]}, teachers: ...}, with only the sheets that are not the same."""
    found = {}
    for kind in KINDS:
        found[kind] = {}
        for head in answer["lists"][kind]:
            for item in head["items"]:
                key = _key(kind, item)
                old = before[kind].get(key)
                if old == now[kind][key] and before["school"] == now["school"]:
                    continue
                left = Counter(json.dumps([day, s], sort_keys=True) for day, s in _sessions(old)) if old else Counter()
                marked = found[kind][key] = []
                for day, session in _sessions(item["sheet"]):
                    same = json.dumps([day, _bare(session)], sort_keys=True)
                    if left[same]:
                        left[same] -= 1
                    else:
                        marked.append(session["id"])
    return found


def page():
    """The answer of عرض وطباعة, with since: [{id, name, groups, teachers}] of every saved table, see _changed."""
    with closing(db.connect()) as con:
        answer = sheets._answer(con)
        now = snapshot(answer)
        answer["since"] = [
            {"id": row["id"], "name": row["name"], **_changed(json.loads(row["sheets"]), now, answer)}
            for row in con.execute("SELECT * FROM saved WHERE sheets IS NOT NULL ORDER BY id DESC")]
    return answer


def _group_lines(old, new):
    """The sessions that are at another time, by subject, in the order of the week."""
    names, times = {}, []
    for sheet in (old, new):
        found = defaultdict(Counter)  # subject -> (place of the day in the week, start)
        for at, day in enumerate(sheet["days"]):
            names[sheet is new, at] = day["name"]
            for piece in day["pieces"]:
                if piece["type"] == "session":
                    found[piece["name"]][at, piece["start"]] += 1
        times.append(found)
    before, now = times
    lines = []
    for subject in dict.fromkeys([*before, *now]):
        gone = sorted((before[subject] - now[subject]).elements())
        come = sorted((now[subject] - before[subject]).elements())
        for i in range(max(len(gone), len(come))):
            was = f"{names[False, gone[i][0]]} {clock(gone[i][1])}" if i < len(gone) else None
            is_ = f"{names[True, come[i][0]]} {clock(come[i][1])}" if i < len(come) else None
            text = MOVED if was and is_ else ADDED if is_ else REMOVED
            lines.append(text.format(name=subject, old=was, new=is_))
    return lines


def _teacher_lines(con, id):
    now = {(r["group_id"], r["kind_id"]): r for r in con.execute(
        "SELECT x.group_id, x.kind_id, t.id, t.name FROM links x JOIN teachers t ON t.id = x.teacher_id")}
    names, others = {}, {}
    for old in con.execute("""SELECT s.*, k.name AS kind FROM saved_links s JOIN kinds k ON k.id = s.kind_id
                              WHERE s.saved_id = ? AND s.group_id IS NOT NULL ORDER BY s.rowid""", [id]):
        new = now.get((old["group_id"], old["kind_id"]))
        name = new["name"] if new else ""
        if name == old["teacher"]:
            continue
        if new and new["id"] == old["teacher_id"]:
            names[NEW_NAME.format(old=old["teacher"], new=name)] = None
        else:
            others[NEW_TEACHER.format(group=old["group_title"], kind=old["kind"], old=old["teacher"] or NOBODY,
                                      new=name or NOBODY)] = None
    return [*names, *others]


def lines(con, row):
    """{sentence} when there is nothing to list, else {groups: [{title, lines}], teachers: [line], sheets: how many}."""
    if not row["sheets"]:
        return {"sentence": NOT_KEPT}
    answer = sheets._answer(con)
    before, now = json.loads(row["sheets"]), snapshot(answer)
    changed = _changed(before, now, answer)
    groups = []
    for head in answer["lists"]["groups"]:
        for item in head["items"]:
            key = str(item["id"])
            if key not in changed["groups"]:
                continue
            old = before["groups"].get(key)
            found = _group_lines(old, now["groups"][key]) if old else [NEW_SHEET]
            groups.append({"title": f"{head['name']} {item['name']}", "lines": found or [OTHER]})
    groups += [{"title": title, "lines": [NO_SHEET]} for title, in con.execute(
        "SELECT group_title FROM saved_links WHERE saved_id = ? AND group_id IS NULL GROUP BY group_title ORDER BY min(rowid)",
        [row["id"]])]
    teachers = _teacher_lines(con, row["id"])
    count = sum(len(changed[kind]) for kind in KINDS)
    if not count and not groups and not teachers:
        return {"sentence": SAME.format(name=row["name"])}
    return {"groups": groups, "teachers": teachers, "sheets": count}
