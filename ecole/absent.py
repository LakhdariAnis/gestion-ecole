"""The page أستاذ غائب: the sessions of one teacher on one day, and who is free at each. Nothing is saved."""
from contextlib import closing

from ecole import api, db
from ecole.check import School
from ecole.reasons import clock
from ecole.sheets import NONE

FREE_DAY = "يوم راحة"
BUSY = "وقت لا يعمل فيه"
NO_SUBJECT = "—"


def answer(parts):
    """absent: {problem, days, teachers, school}
    absent/<teacher>/<day>: {sessions: [{time, group, subject, free: [{id, name, same, present, word}]}]}"""
    with closing(db.connect()) as con:
        school = School(con)
        if not parts:
            return _choices(con, school)
        try:
            teacher, day = (int(part) for part in parts)
            absent = school.teachers[teacher]
            school.days[day]
        except (ValueError, KeyError) as error:
            raise api.Refused(404, api.GONE) from error
        return {"sessions": _sessions(school, absent, day)}


def _choices(con, school):
    kinds = dict(con.execute("SELECT id, name FROM kinds").fetchall())
    return {
        "problem": None if any(school.sessions.values()) else NONE,
        "days": [{"id": id, "name": name} for id, name in school.days.items()],
        "teachers": [{"id": t["id"], "name": t["name"], "kind": kinds[t["kind_id"]]}
                     for t in sorted(school.teachers.values(), key=lambda t: (t["kind_id"], t["id"]))],
        "school": dict(con.execute("SELECT key, value FROM school").fetchall()),
    }


def _uses(school, day):
    """teacher -> [(start, end, group, subject)] of this day."""
    found = {id: [] for id in school.teachers}
    for id, group in school.groups.items():
        if group["has_timetable"]:
            for s in school.sessions[id]:
                teacher = school.teacher(group, s)
                if s["day_id"] == day and teacher is not None:
                    line = school.lines[s["line_id"]]
                    name = line["label"] or school.subjects[line["subject_id"]]["name"]
                    found[teacher].append((s["start"], s["end"], group["title"], name))
        else:  # no timetable: the teacher is there all the time
            for (g, _), teacher in school.links.items():
                if g == id:
                    found[teacher] += [(b["start"], b["end"], group["title"], NO_SUBJECT) for b in school.blocks[id].get(day, ())]
    return found


def _sessions(school, absent, day):
    uses = _uses(school, day)

    def one(teacher, start, end):
        mine = uses[teacher["id"]]
        word = ""
        if teacher["free_day"] != "off" and (teacher["free_day_id"] == day or teacher["free_day_id"] is None and not mine):
            word = FREE_DAY
        elif any(b["day_id"] == day and b["start"] < end and start < b["end"] for b in school.busy.get(teacher["id"], ())):
            word = BUSY
        return {"id": teacher["id"], "name": teacher["name"], "same": teacher["kind_id"] == absent["kind_id"],
                "present": any(e <= start for _, e, *_ in mine) and any(s >= end for s, *_ in mine), "word": word}

    found = []
    for start, end, group, subject in sorted(uses[absent["id"]], key=lambda use: use[:2]):
        free = [one(t, start, end) for t in school.teachers.values()
                if t["id"] != absent["id"] and not any(s < end and start < e for s, e, *_ in uses[t["id"]])]
        free.sort(key=lambda t: (bool(t["word"]), not t["same"], not t["present"]))
        found.append({"time": f"{clock(start)} - {clock(end)}", "group": group, "subject": subject, "free": free})
    return found
