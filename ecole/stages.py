"""The way from an empty school to the printed timetable: nine stages, and the home page, which shows the same line.

What is missing comes from the checks that exist: reasons.find() before the solver, check() for the saved timetable.
The names of the stages are in ecole/web/app.js.
"""
from contextlib import closing

from ecole import api, db, reasons
from ecole.api import counted, titles
from ecole.check import check

STAGES = ("school", "times", "rooms", "teachers", "groups", "hours", "links", "generate", "sheets")
# The stage of a page that a Reason names, when it is not the page itself.
OF_PAGE = {"days": "times", "kinds": "teachers", "rules": "hours"}
NAMED = 4  # groups are named up to this many

LOOK = "راجع معلومات هذه المرحلة، ثم اضغط على «التالي»."
READY = "التوقيت جاهز. يمكنك أن تعرضه وتطبعه."


def answer(method, parts, body=None):
    with closing(db.connect()) as con:
        if (method, parts) == ("GET", ["home"]):
            return home(con)
        if (method, parts) == ("POST", ["stages"]):
            api.run(_look, con, body, True)
        elif (method, parts) != ("GET", ["stages"]):
            raise api.Refused(404, api.UNKNOWN)
        return line(con)


def _look(con, body, sure):
    """He has looked at a stage: {"stage": "rooms"}, or at a level: {"level": 3}."""
    match body:
        case {"stage": stage} if len(body) == 1 and stage in db.LOOKED:
            con.execute("INSERT OR IGNORE INTO looked VALUES (?)", [stage])
        case {"level": int(level)} if len(body) == 1:
            con.execute("INSERT INTO ready_levels VALUES (?) ON CONFLICT DO NOTHING", [level])
        case _:
            raise api.Refused(400, api.INCOMPLETE)


def line(con):
    """stages: {stage, state, sentence} in their order. state: done, todo, or problem: something is missing in a stage
    that he left behind. sentence: what is missing, also in a stage that he has not reached yet, or None.
    next: the stage where he goes on."""
    missing = {}
    for stage, sentence in _missing(con):
        missing.setdefault(stage, sentence)
    is_made = con.execute("SELECT 1 FROM sessions").fetchone() is not None
    done = {row[0] for row in con.execute("SELECT stage FROM looked")}
    if not con.execute("SELECT 1 FROM levels WHERE has_timetable AND id NOT IN (SELECT level_id FROM ready_levels)").fetchone():
        done.add("hours")
    if is_made:
        done.add("generate")
    else:
        done.discard("sheets")
    stages = [{"stage": stage, "sentence": missing.get(stage),
               "state": "problem" if stage in missing and (is_made or stage in done) else "done" if stage in done else "todo"}
              for stage in STAGES]
    # With a timetable, a stage that he never opened does not keep him from printing.
    stops = ("problem",) if is_made else ("problem", "todo")
    return {"stages": stages, "next": next((s["stage"] for s in stages if s["state"] in stops), "sheets")}


def home(con):
    school = dict(con.execute("SELECT key, value FROM school").fetchall())
    now = line(con)
    here = next(s for s in now["stages"] if s["stage"] == now["next"])
    return now | {
        "name": school.get("name", ""),
        "year": school.get("year", ""),
        "counts": {table: counted(_count(con, table), table) for table in ("teachers", "groups", "rooms")},
        "sentence": here["sentence"] or (READY if here["stage"] == "sheets" else LOOK),
        "week": _week(con),
    }


def _count(con, table):
    return con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]


def _week(con):
    """The timetable of the first group, as a picture for the home page: for each day [{start, minutes, color}]."""
    days = {}
    for s in con.execute("""
            SELECT s.day_id, s.start, s.minutes, j.color FROM sessions s JOIN days d ON d.id = s.day_id
            JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id
            WHERE d.active AND s.group_id = (SELECT min(group_id) FROM sessions) ORDER BY d.pos, d.id, s.start"""):
        days.setdefault(s["day_id"], []).append({"start": s["start"], "minutes": s["minutes"], "color": s["color"]})
    return [*days.values()]


def _missing(con):
    """(stage, sentence) of all that is missing. The first one of a stage is the one to show."""
    if not con.execute("SELECT 1 FROM school WHERE key = 'name' AND value <> ''").fetchone():
        yield "school", "اسم المؤسسة فارغ. الحل: اكتبه في الخانة «المؤسسة»."
    if not _count(con, "rooms"):
        yield "rooms", "لا توجد حجرات. الحل: أضف الحجرات."
    if not _count(con, "teachers"):
        yield "teachers", "لا يوجد أساتذة. الحل: أضف الأساتذة."
    if not _count(con, "groups"):
        yield "groups", "لا توجد أفواج. الحل: أضف الأفواج."
    # A group needs a teacher, and one for each type of teacher among its subjects.
    no_teacher = titles(con, """
        WHERE NOT EXISTS (SELECT 1 FROM links WHERE group_id = g.id) OR l.has_timetable AND EXISTS (
            SELECT 1 FROM lines n JOIN subjects s ON s.id = n.subject_id WHERE n.level_id = g.level_id
            AND NOT EXISTS (SELECT 1 FROM links k WHERE k.group_id = g.id AND k.kind_id = s.kind_id))""")
    empty = []
    for groups, text in ((titles(con, "WHERE g.room_id IS NULL"), "بدون حجرة"),
                         (no_teacher, {1: "ينقصه أستاذ", 2: "ينقصهما أستاذ"}.get(len(no_teacher), "ينقصها أستاذ"))):
        if groups:
            names = f" ({'، '.join(groups)})" if len(groups) <= NAMED else ""
            empty.append(f"{counted(len(groups), 'groups')} {text}{names}")
    if empty:
        yield "links", f"{'، و'.join(empty)}. الحل: اضغط على «اقتراح توزيع تلقائي»، أو املأ الخانات الفارغة."
    for reason in reasons.find(con):
        if reason.level == "stop":
            yield OF_PAGE.get(reason.page, reason.page), reason.sentence

    no_timetable = con.execute("""
        SELECT count(*) FROM groups g JOIN levels l ON l.id = g.level_id
        WHERE l.has_timetable AND NOT EXISTS (SELECT 1 FROM sessions WHERE group_id = g.id)""").fetchone()[0]
    if no_timetable:
        yield "generate", f"{counted(no_timetable, 'groups')} بدون توقيت. الحل: أنشئ التوقيت."
    if not con.execute("SELECT 1 FROM sessions").fetchone():
        return
    broken = [b for b in check(con) if b.mode == "strict"]
    if broken and api.only_school_rules(broken):
        yield "sheets", api.rules_broken(broken)
    elif broken:
        yield "generate", f"{_outdated(con, [b.group for b in broken])} لم يعد يوافق معلومات المدرسة. الحل: أنشئ التوقيت من جديد."


def _outdated(con, broken):
    """The timetable of which groups. broken: what the checker says: a group, two groups as "a + b", or none."""
    names = {name for both in broken for name in both.split(" + ")}
    groups = [row for row in con.execute("""SELECT l.name AS level, l.name || ' ' || g.name AS title FROM groups g
                                            JOIN levels l ON l.id = g.level_id ORDER BY l.pos, g.id""")
              if row["title"] in names]
    if not groups:  # only a teacher
        return "التوقيت"
    shown = [g["title"] for g in groups] if len(groups) <= NAMED else dict.fromkeys(g["level"] for g in groups)
    return f"توقيت {counted(len(groups), 'groups', len(groups) == 2)} ({'، '.join(shown)})"
