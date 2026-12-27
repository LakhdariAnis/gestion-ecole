"""The window «أوقات لا يعمل فيها» of the page الأساتذة: the mornings and afternoons of one teacher.

The table `busy` holds times in minutes. The page knows only halves of a day: the morning is from midnight to the
beginning of the afternoon (ecole/check.py), the afternoon from there to midnight.
"""
from contextlib import closing

from ecole import api, db
from ecole.check import School

END = 24 * 60
MODES = ("strict", "preferred")

USED = ("لهذا الأستاذ {n} في هذه الأوقات في التوقيت الحالي. "
        "الحل: انقلها في صفحة «عرض وطباعة»، أو أنشئ التوقيت من جديد.")
NOBODY = ("{group}: لا يوجد من يملأ كل هذا الوقت، لأن الأساتذة الآخرين لا يدرّسون هذا الفوج إلا {others}. "
          "الحل: قلّل هذه الأوقات، أو اجعلها «مفضلة».")


def answer(method, parts, body=None):
    """GET busy-times/<teacher>: name, days [{id, name, halves}], marked [[day, half]], mode. half 0: the morning.
    PUT busy-times/<teacher> {marked, mode}: message, a sentence or ""."""
    if method not in ("GET", "PUT") or len(parts) != 1:
        raise api.Refused(404, api.UNKNOWN)
    with closing(db.connect()) as con:
        if method == "GET":
            return _window(con, parts[0])
        return api.run(lambda con, body, sure: _save(con, parts[0], body), con, body, False)


def _teacher(school, id):
    teacher = next((t for t in school.teachers.values() if str(t["id"]) == id), None)
    if not teacher:
        raise api.Refused(404, api.GONE)
    return teacher


def _halves(school):
    """The study days in their order, each with the halves in which some group studies."""
    noon = school.afternoon
    found = {}
    for id, group in school.groups.items():
        if group["has_timetable"]:
            for day, blocks in school.blocks[id].items():
                for b in blocks:
                    some = found.setdefault(day, set())
                    if noon is None or b["start"] < noon:
                        some.add(0)
                    if noon is not None and b["end"] > noon:
                        some.add(1)
    return {day: sorted(found[day]) for day in school.days if day in found}


def _range(school, half):
    noon = END if school.afternoon is None else school.afternoon
    return (0, noon) if half == 0 else (noon, END)


def _window(con, id):
    school = School(con)
    teacher = _teacher(school, id)
    days = _halves(school)
    rows = school.busy.get(teacher["id"], ())
    marked = {(b["day_id"], int(b["start"] > 0 and school.afternoon is not None)) for b in rows}
    return {"name": teacher["name"],
            "days": [{"id": day, "name": school.days[day], "halves": halves} for day, halves in days.items()],
            "marked": sorted(marked),
            # One choice for all times of a teacher. Strict if one of them is.
            "mode": "preferred" if rows and all(b["mode"] == "preferred" for b in rows) else "strict"}


def _save(con, id, body):
    school = School(con)
    teacher = _teacher(school, id)
    days = _halves(school)
    values = api.cleaned_keys(body, ("marked", "mode"))
    marked, mode = values.get("marked"), values.get("mode")
    if mode not in MODES or not isinstance(marked, list) or not all(
            isinstance(at, list) and len(at) == 2 and type(at[0]) is int and type(at[1]) is int
            and at[1] in days.get(at[0], ()) for at in marked):
        raise api.Refused(400, api.INCOMPLETE)
    marked = sorted({tuple(at) for at in marked})
    # Only the days on show: the times of a day without study are kept for when it comes back.
    con.executemany("DELETE FROM busy WHERE teacher_id = ? AND day_id = ?", [(teacher["id"], day) for day in days])
    times = [(day, *_range(school, half)) for day, half in marked]
    con.executemany("INSERT INTO busy (teacher_id, day_id, start, end, mode) VALUES (?, ?, ?, ?, ?)",
                    [(teacher["id"], *time, mode) for time in times])
    return {"message": " ".join(_advice(school, teacher, times, mode))}


def _advice(school, teacher, times, mode):
    def overlap(day, start, end):
        return sum(max(0, min(end, b) - max(start, a)) for d, a, b in times if d == day)

    used = sum(bool(overlap(s["day_id"], s["start"], s["end"]))
               for id, group in school.groups.items() for s in school.sessions[id]
               if s["day_id"] in school.days and school.teacher(group, s) == teacher["id"])
    if used:
        yield USED.format(n=api.counted(used, "sessions"))
    # The group of a teacher of one group has no empty time: the others must fill what this teacher cannot.
    if mode != "strict":
        return
    for id, group in school.groups.items():
        kind = teacher["kind_id"]
        if not (group["has_timetable"] and school.links.get((id, kind)) == teacher["id"] and teacher["homeroom"]):
            continue
        others = sum(n["minutes"] * n["count"] for n in school.lines.values()
                     if n["level_id"] == group["level_id"] and school.subjects[n["subject_id"]]["kind_id"] != kind)
        if sum(overlap(day, b["start"], b["end"]) for day, some in school.blocks[id].items() for b in some) > others:
            yield NOBODY.format(group=group["title"], others=api.hours(others))
