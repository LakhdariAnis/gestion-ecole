"""The pages القواعد، أنواع الأساتذة، مجموعات الحصص and معلومات المؤسسة; a new school year; back to the starting values of a page.

A mode, a type and a text of the school are saved as rows by ecole/api.py.
"""
import re
import sqlite3
from collections import Counter
from contextlib import closing

from ecole import api, check, db, reasons, wording

SEASON = ("بداية الموسم الدراسي {year}؟ يحذف التوقيت الأسبوعي لكل الأفواج. "
          "يبقى الأساتذة والأفواج والحجرات وكل الإعدادات. تحفظ نسخة من كل شيء قبل ذلك.")
NO_YEAR = "الموسم الدراسي ليس فيه سنة. اكتبه أولا، مثل 2026/2027."
BUSY = "البرنامج ينشئ التوقيت الآن. انتظر حتى ينتهي، أو أوقفه، ثم حاول من جديد."

RESET = {
    "hours": "إعادة المستويات والمواد وكل الحصص إلى القيم الأصلية؟ تضيع تغييراتك في صفحتي المستويات والمواد.",
    "times": "إعادة الأوقات والأيام والدوام إلى القيم الأصلية؟ تضيع تغييراتك في صفحتي أوقات الدراسة والأيام والدوام.",
    "rules": "إعادة القواعد وأنواع الأساتذة ومجموعات الحصص إلى القيم الأصلية؟ تضيع تغييراتك في هذه الصفحات الثلاث.",
    "school": "إعادة معلومات المؤسسة إلى القيم الأصلية؟ تضيع النصوص التي كتبتها. لا تتغير أسماء المؤسسة والمديرية والمقاطعة والمدير، ولا الموسم الدراسي.",
}
WHAT_STAYS = " ما أضفته أنت يحذف، إلا إذا كان مستعملا. الأساتذة والأفواج والتوقيت الحالي لا يحذف منها شيء."

NOT_CHOSEN = "اختر مادة أو مجموعة في كل خانة."
NO_DAYS = "اختر يوما واحدا على الأقل."
NO_LEVELS = "اختر مستوى واحدا على الأقل."
SAME_SESSIONS = "اخترت الحصص نفسها في الخانتين. اختر حصصا مختلفة."
SAME_RULE = "توجد هذه القاعدة من قبل. غيّر القاعدة الموجودة."
AS_PREFERRED = "{reason}\n\nهل تحفظ القاعدة الجديدة «مفضلة»؟"
NO_SESSIONS = "لا توجد الآن حصص لهذه القاعدة في المستويات المختارة، فلا تغيّر شيئا."
NO_TIMETABLE = "لا يوجد توقيت بعد. يحترمها البرنامج عندما تنشئ التوقيت."
IS_KEPT = "التوقيت الحالي يحترمها."
IS_BROKEN = "التوقيت الحالي يخالفها في {places}. يحترمها البرنامج عندما تنشئ توقيتا جديدا."

INSPECTOR = "إضافة قواعد السيد المفتش؟ قواعدك الموجودة تبقى كما هي. القواعد الجديدة:\n{rules}"
NOT_HARD = "\nوتخرج حصص «{name}» من «{hard}»، لأن مكانها بعد الفترة الأولى."
MODES = {"strict": "إجبارية", "preferred": "مفضلة", "off": "ملغاة"}


def answer(method, parts, body=None, sure=False):
    with closing(db.connect()) as con:
        if method == "GET" and len(parts) == 1 and parts[0] in PAGES:
            return PAGES[parts[0]](con)
        if method != "POST" or len(parts) != 1 or parts[0] not in ACTIONS:
            raise api.Refused(404, api.UNKNOWN)
        return api.run(ACTIONS[parts[0]], con, body, sure) or {}


def _rows(con, sql):
    return [dict(row) for row in con.execute(sql)]


def rules(con):
    """rules: sentence, mode, and where it is saved: table, id, field; modes: the ones to choose;
              about: what _save_rule() takes, None for a rule of a type of teacher
    sets, subjects, days, levels: id, name: what a rule can be about"""
    levels = _rows(con, "SELECT id, name FROM levels WHERE has_timetable ORDER BY pos, id")
    found = []
    for r in api.rules(con):
        chosen = {table: [row[0] for row in con.execute(f"SELECT {column} FROM {table} WHERE rule_id = ?", [r["id"]])]
                  for table, column in (("rule_days", "day_id"), ("rule_levels", "level_id"))}
        about = {key: r[key] for key in RULE} | {
            "days": chosen["rule_days"], "levels": [n["id"] for n in levels] if r["all_levels"] else chosen["rule_levels"]}
        found.append({"table": "rules", "id": r["id"], "field": "mode", "mode": r["mode"], "sentence": r["sentence"], "about": about})
    # A teacher with one group works every day, the others have a whole day.
    for k in _rows(con, "SELECT * FROM kinds ORDER BY homeroom, id"):
        for field in ("free_afternoon",) if k["homeroom"] else ("free_day", "no_holes"):
            found.append({"table": "kinds", "id": k["id"], "field": field, "mode": k[field],
                          "sentence": wording.of_kind(field, k["name"]), "about": None})
    for rule in found:  # some empty time always stays: the school has breaks
        rule["modes"] = [mode for mode in ("strict", "preferred", "off") if (rule["field"], mode) != ("no_holes", "strict")]
    return {"rules": found, "levels": levels,
            "sets": _rows(con, "SELECT id, name FROM sets ORDER BY id"),
            "subjects": _rows(con, "SELECT id, name FROM subjects ORDER BY id"),
            "days": _rows(con, "SELECT id, name FROM days WHERE active OR id IN (SELECT day_id FROM rule_days) ORDER BY pos, id")}


RULE = ("id", "type", "choice", "set_a", "subject_a", "set_b", "subject_b")


def _write_rule(con, body):
    """A new rule, which is strict, or with an id other values for this one, which keeps its mode. days, levels: ids.
    Returns its row."""
    api.cleaned_keys(body, (*RULE, "days", "levels"))
    values = dict.fromkeys(RULE) | {"choice": ""} | api.cleaned({key: body.get(key) for key in ("type", *body) if key in RULE}, RULE)
    chosen = [body.get(key, []) for key in ("days", "levels")]
    if not all(isinstance(ids, list) and all(type(id) is int for id in ids) for ids in chosen):
        raise api.Refused(400, api.INCOMPLETE)
    days, levels = map(set, chosen)
    id = values.pop("id")
    a, b = ((values[f"set_{side}"], values[f"subject_{side}"]) for side in "ab")
    if a == (None, None) or b == (None, None) and values["type"] in check.TWO:
        raise api.Refused(409, NOT_CHOSEN)
    if values["type"] == "days" and not days:
        raise api.Refused(409, NO_DAYS)
    if not levels:
        raise api.Refused(409, NO_LEVELS)
    if a == b or _lines_of(con, *b) and _lines_of(con, *b) <= _lines_of(con, *a):
        raise api.Refused(409, SAME_SESSIONS)
    timed = {row[0] for row in con.execute("SELECT id FROM levels WHERE has_timetable")}
    values["all_levels"] = int(levels >= timed)
    if id is None:
        id = _insert(con, "rules", values | {"mode": "strict"})
    else:
        for table in ("rule_days", "rule_levels"):
            con.execute(f"DELETE FROM {table} WHERE rule_id = ?", [id])
        if not con.execute(f"UPDATE rules SET {', '.join(f'{key} = ?' for key in values)} WHERE id = ?",
                           [*values.values(), id]).rowcount:
            raise api.Refused(404, api.GONE)
    con.executemany("INSERT INTO rule_days VALUES (?, ?)", [(id, day) for day in sorted(days)])
    if not values["all_levels"]:
        con.executemany("INSERT INTO rule_levels VALUES (?, ?)", [(id, level) for level in sorted(levels)])
    says = _what_rules_say(con)
    if list(says.values()).count(says[id]) > 1:
        raise api.Refused(409, SAME_RULE)
    return con.execute("SELECT * FROM rules WHERE id = ?", [id]).fetchone()


def _lines_of(con, set_id, subject_id):
    """The ids of the lines of a set or a subject, in all levels."""
    return {row[0] for row in con.execute("""SELECT id FROM lines n WHERE level_id IS NOT NULL AND (subject_id = ? OR EXISTS (
        SELECT 1 FROM members m WHERE m.set_id = ? AND (m.line_id = n.id OR m.subject_id = n.subject_id)))""", [subject_id, set_id])}


def _what_rules_say(con):
    """{id of a rule: something that is equal when two rules say the same, whatever their mode}"""
    found = {}
    for r in _rows(con, "SELECT * FROM rules"):
        sides = [(r[f"set_{side}"], r[f"subject_{side}"]) for side in "ab"]
        more = [frozenset(row[0] for row in con.execute(sql, [r["id"]])) for sql in (
            "SELECT day_id FROM rule_days WHERE rule_id = ?", "SELECT level_id FROM rule_levels WHERE rule_id = ?")]
        turned = r["type"] in ("not_same_day", "not_next_day")  # A and B can change places
        found[r["id"]] = r["type"], r["choice"], frozenset(sides) if turned else tuple(sides), *more, r["all_levels"]
    return found


def _clashes(con):
    """What strict rules make impossible, as far as it can be counted: sentences."""
    return [r.sentence for r in reasons.find(con) if (r.level, r.page) == ("stop", "rules")]


def _save_rule(con, body, sure):
    before = _clashes(con)
    rule = _write_rule(con, body)
    new = [text for text in _clashes(con) if text not in before] if rule["mode"] == "strict" else []
    if new and not sure:
        raise api.Question(AS_PREFERRED.format(reason=new[0]))
    if new:
        con.execute("UPDATE rules SET mode = 'preferred' WHERE id = ?", [rule["id"]])
    return {"id": rule["id"]}


def _try_rule(con, body, sure):
    """What _save_rule() would save. sentence: of the rule, now: what the saved timetable says, isKept; or problem"""
    try:
        before = _clashes(con)
        rule = _write_rule(con, body)
        id = rule["id"]
        found = {"sentence": wording.of_school(con)[id], "isKept": False}
        if rule["mode"] == "off":  # nothing counts a rule that is off
            con.execute("UPDATE rules SET mode = 'preferred' WHERE id = ?", [id])
        kept, n = check.kept(con, check.check(con)).get(id, (0, None))
        new = [text for text in _clashes(con) if text not in before]
        if new:
            return found | {"problem": new[0]}
        if n is None:
            return found | {"now": NO_SESSIONS}
        if not con.execute("SELECT 1 FROM sessions").fetchone():
            return found | {"now": NO_TIMETABLE, "isKept": True}
        if kept == n:
            return found | {"now": IS_KEPT, "isKept": True}
        return found | {"now": IS_BROKEN.format(places=api.counted(n - kept, "places", after_in=True))}
    except api.Refused as error:
        return {"problem": str(error)}
    finally:
        con.rollback()


def kinds(con):
    rows = _rows(con, """SELECT k.id, k.name, k.homeroom, (SELECT count(*) FROM teachers WHERE kind_id = k.id) AS teachers
                         FROM kinds k ORDER BY k.id""")
    for row in rows:
        n = row["teachers"]
        row["teachers"] = api.counted(n, "teachers") if n else ""
        row["subjects"] = "، ".join(s["name"] for s in con.execute(
            "SELECT name FROM subjects WHERE kind_id = ? ORDER BY id", [row["id"]]))
    return {"rows": rows}


def _sessions(con):
    """{subject: [{label, minutes, lines: {id of a line: its level}}]}: a session is the same in all levels."""
    found = {}
    for n in con.execute("""SELECT n.*, l.name AS level FROM lines n JOIN levels l ON l.id = n.level_id
                            ORDER BY l.pos, l.id, n.id"""):
        some = found.setdefault(n["subject_id"], {})
        session = some.setdefault((n["label"], n["minutes"]), {"label": n["label"], "minutes": n["minutes"], "lines": {}})
        session["lines"][n["id"]] = n["level"]
    return {subject: [*some.values()] for subject, some in found.items()}


def sets(con):
    """rows: id, name, fixed (whether the name stays), subjects: the whole ones, lines: of the other subjects,
             contents and rules: texts, a line for each part
    subjects: id, name, sessions: [{name, lines}]"""
    sessions = _sessions(con)
    subjects = [s | {"sessions": sessions.get(s["id"], [])} for s in _rows(con, "SELECT id, name FROM subjects ORDER BY id")]
    for subject in subjects:
        for session in subject["sessions"]:
            session["name"] = f"{session['label']} {session['minutes']} دقيقة".strip()
    rules, rows = api.rules(con), _rows(con, "SELECT id, name FROM sets ORDER BY id")
    for row in rows:
        members = con.execute("SELECT subject_id, line_id FROM members WHERE set_id = ?", [row["id"]]).fetchall()
        whole, lines = ({m[column] for m in members} - {None} for column in ("subject_id", "line_id"))
        whole |= {s["id"] for s in subjects if s["sessions"] and all(lines >= n["lines"].keys() for n in s["sessions"])}
        parts = ["، ".join(s["name"] for s in subjects if s["id"] in whole)]
        row |= {"fixed": row["name"] == db.HARD, "subjects": sorted(whole), "lines": []}
        for subject in subjects:
            chosen = []
            for session in subject["sessions"] if subject["id"] not in whole else ():
                here = {id: level for id, level in session["lines"].items() if id in lines}
                row["lines"] += here
                if here:  # the box of the page hours can choose it in some levels only
                    some = f" ({'، '.join(dict.fromkeys(here.values()))})" if len(here) < len(session["lines"]) else ""
                    chosen.append(session["name"] + some)
            if chosen:
                parts.append(f"{subject['name']}: {'، '.join(chosen)}")
        row["contents"] = "\n".join(filter(None, parts))
        row["rules"] = "\n".join(r["sentence"] for r in rules if row["id"] in (r["set_a"], r["set_b"]))
    return {"rows": rows, "subjects": [{"id": s["id"], "name": s["name"], "sessions": [
        {"name": n["name"], "lines": [*n["lines"]]} for n in s["sessions"]]} for s in subjects]}


def _save_set(con, body, sure):
    """A new set, or with an id another name and other members for this one. subjects, lines: ids, as sets() gives them."""
    api.cleaned_keys(body, ("id", "name", "subjects", "lines"))
    values = api.cleaned({key: body.get(key) for key in ("id", "name")}, ("id", "name"))
    chosen = [body.get(key) for key in ("subjects", "lines")]
    if not all(isinstance(ids, list) and all(type(id) is int for id in ids) for ids in chosen):
        raise api.Refused(400, api.INCOMPLETE)
    subjects, lines = map(set, chosen)
    here = {row["id"] for row in con.execute("SELECT id FROM subjects")}
    subject_of = {row["id"]: row["subject_id"] for row in con.execute("SELECT id, subject_id FROM lines WHERE level_id IS NOT NULL")}
    if not (subjects <= here and lines <= subject_of.keys()):
        raise api.Refused(409, api.STALE)
    id, name = values["id"], values["name"]
    if id is None:
        id, = con.execute("INSERT INTO sets (name) VALUES (?) RETURNING id", [name]).fetchone()
    else:
        api.keep_hard(con, id, name)
        if not con.execute("UPDATE sets SET name = ? WHERE id = ?", [name, id]).rowcount:
            raise api.Refused(404, api.GONE)
        con.execute("DELETE FROM members WHERE set_id = ?", [id])
    con.executemany("INSERT INTO members (set_id, subject_id) VALUES (?, ?)", [(id, s) for s in sorted(subjects)])
    con.executemany("INSERT INTO members (set_id, line_id) VALUES (?, ?)",
                    [(id, n) for n in sorted(lines) if subject_of[n] not in subjects])
    return {"id": id}


def _season(con, body, sure):
    """The next school year: without the timetable."""
    year = con.execute("SELECT value FROM school WHERE key = 'year'").fetchone()
    following = re.sub(r"\d+", lambda number: str(int(number[0]) + 1), year["value"] if year else "")
    if not re.search(r"\d", following):
        raise api.Refused(409, NO_YEAR)
    if not sure:
        raise api.Question(SEASON.format(year=following))
    db.copy("season")
    con.execute("DELETE FROM sessions")
    con.execute("DELETE FROM lines WHERE level_id IS NULL")
    con.execute("UPDATE school SET value = ? WHERE key = 'year'", [following])


def _reset(con, body, sure):
    page = api.cleaned(body, ("page",)).get("page")
    if page not in RESET:
        raise api.Refused(400, api.INCOMPLETE)
    if not sure:
        raise api.Question(RESET[page] + WHAT_STAYS * (page != "school"))
    db.copy(f"reset-{page}")
    with closing(db.start_values()) as start:
        {"hours": _reset_hours, "times": _reset_times, "rules": _reset_rules, "school": _reset_school}[page](con, start)


def _match(con, table, first):
    """{id in the starting values: id here}: the row with the same name, else the one with the same id."""
    here = {row["id"]: row["name"] for row in con.execute(f"SELECT id, name FROM {table}")}
    ids = {name: id for id, name in here.items()}
    names = {row["name"] for row in first}
    found = {}
    for row in first:
        if row["name"] in ids:
            found[row["id"]] = ids[row["name"]]
        elif row["id"] in here and here[row["id"]] not in names:
            found[row["id"]] = row["id"]
    return found


def _put_back(con, table, first, columns=()):
    """These columns of all rows as they were in the beginning. A row that he removed comes back whole."""
    found = _match(con, table, first)
    for row in first:
        if row["id"] in found:
            for column in columns:
                con.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?", [row[column], found[row["id"]]])
        else:
            taken = con.execute(f"SELECT 1 FROM {table} WHERE id = ?", [row["id"]]).fetchone()
            found[row["id"]] = _insert(con, table, row | {"id": None if taken else row["id"]})
    return found


def _insert(con, table, row):
    return con.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))}) RETURNING rowid",
                       [*row.values()]).fetchone()[0]


def _remove_added(con, table, found):
    """What he added, except what is in use: that comes last, if the table has an order."""
    for id, in con.execute(f"SELECT id FROM {table}").fetchall():
        if id in found.values():
            continue
        try:
            con.execute(f"DELETE FROM {table} WHERE id = ?", [id])
        except sqlite3.IntegrityError:
            if table in ("levels", "days", "shifts"):
                con.execute(f"UPDATE {table} SET pos = pos + ? WHERE id = ?", [len(found), id])


def _reset_hours(con, start):
    kinds = _put_back(con, "kinds", _rows(start, "SELECT * FROM kinds"))
    subjects = _put_back(con, "subjects",
                         [s | {"kind_id": kinds[s["kind_id"]]} for s in _rows(start, "SELECT * FROM subjects")],
                         ("name", "short", "color", "kind_id", "max_per_day"))
    first = _rows(start, "SELECT * FROM levels")
    before = _match(con, "levels", first)
    levels = _put_back(con, "levels", first, ("name", "pos", "has_timetable"))
    _put_times(con, start, {id: here for id, here in levels.items() if id not in before})

    # A line that is as in the beginning stays: the timetable has sessions of it.
    columns = ("level_id", "subject_id", "label", "minutes", "count")
    lines = f"SELECT n.*, {api.IS_HARD} AS hard FROM lines n WHERE level_id IS NOT NULL ORDER BY id"
    wanted = [(levels[n["level_id"]], subjects[n["subject_id"]], *(n[c] for c in columns[2:]), n["hard"])
              for n in _rows(start, lines)]
    missing = Counter(wanted)
    for n in _rows(con, lines):
        line = *(n[c] for c in columns), n["hard"]
        if missing[line]:
            missing[line] -= 1
        elif n["level_id"] in levels.values():
            api.remove_lines(con, "id = ?", [n["id"]])
    names = {row["name"]: row["id"] for row in _rows(con, "SELECT * FROM sets")}
    sets = {row["id"]: names[row["name"]] for row in _rows(start, "SELECT * FROM sets") if row["name"] in names}
    in_sets = {}
    for n in _rows(start, "SELECT n.*, m.set_id FROM lines n JOIN members m ON m.line_id = n.id"):
        in_sets.setdefault((levels[n["level_id"]], subjects[n["subject_id"]], *(n[c] for c in columns[2:])), []).append(n["set_id"])
    for line in wanted:
        if missing[line]:
            missing[line] -= 1
            id = _insert(con, "lines", dict(zip(columns, line)))
            con.executemany("INSERT OR IGNORE INTO members (set_id, line_id) VALUES (?, ?)",
                            [(sets[s], id) for s in in_sets.get(line[:-1], ()) if s in sets])
    _remove_added(con, "levels", levels)
    _remove_added(con, "subjects", subjects)


def _reset_times(con, start):
    days = _put_back(con, "days", _rows(start, "SELECT * FROM days"), ("name", "pos", "active"))
    shifts = _put_back(con, "shifts", _rows(start, "SELECT * FROM shifts"), ("name", "pos"))
    _put_times(con, start, _match(con, "levels", _rows(start, "SELECT * FROM levels")))
    _remove_added(con, "shifts", shifts)
    _remove_added(con, "days", days)


def _put_times(con, start, levels):
    """The times that these levels had in the beginning, in the shifts and on the days that are still here."""
    shifts, days = (_match(con, table, _rows(start, f"SELECT * FROM {table}")) for table in ("shifts", "days"))
    for level in levels.values():
        for shift in shifts.values():
            con.execute("DELETE FROM blocks WHERE level_id = ? AND shift_id = ?", [level, shift])
    for b in _rows(start, "SELECT * FROM blocks ORDER BY id"):
        if b["level_id"] in levels and b["shift_id"] in shifts and b["day_id"] in days:
            _insert(con, "blocks", b | {"id": None, "level_id": levels[b["level_id"]],
                                        "shift_id": shifts[b["shift_id"]], "day_id": days[b["day_id"]]})


def _reset_rules(con, start):
    kinds = _put_back(con, "kinds", _rows(start, "SELECT * FROM kinds"), ("name", "homeroom", "free_day", "free_afternoon", "no_holes", "words"))
    _remove_added(con, "kinds", kinds)
    subjects = _match(con, "subjects", _rows(start, "SELECT * FROM subjects"))
    sets = _put_back(con, "sets", _rows(start, "SELECT * FROM sets"), ("name",))
    _reset_members(con, start, sets)
    con.execute("DELETE FROM rules")
    for r in _rows(start, "SELECT * FROM rules ORDER BY id"):
        _start_rule(con, start, r, subjects, sets)
    _remove_added(con, "sets", sets)


def _start_rule(con, start, r, subjects, sets):
    """Insert this rule of the beginning, with the ids of here. Returns its id, or None when he removed the subject."""
    here = {side: ids.get(r[side]) for side, ids in (("subject_a", subjects), ("subject_b", subjects),
                                                     ("set_a", sets), ("set_b", sets)) if r[side]}
    if not all(here.values()):
        return None
    id = _insert(con, "rules", r | here | {"id": None})
    # Counted from the end of the week: the inspector says "the last study day", not its name.
    week = "SELECT id FROM days WHERE active ORDER BY pos DESC, id DESC"
    days = dict(zip((row[0] for row in start.execute(week)), (row[0] for row in con.execute(week).fetchall())))
    for day, in start.execute("SELECT day_id FROM rule_days WHERE rule_id = ?", [r["id"]]):
        if day in days:
            con.execute("INSERT INTO rule_days VALUES (?, ?)", [id, days[day]])
    return id


def _inspector(con, body, sure):
    """Add the rules on the sheet of the inspector that are not here yet. A rule of the same type about the same sessions
    is there already, also when he changed its mode, its place or its days. added: how many."""
    with closing(db.start_values()) as start:
        before = _clashes(con)
        subjects = _match(con, "subjects", _rows(start, "SELECT * FROM subjects"))
        rules = [r for r in _rows(start, "SELECT * FROM rules ORDER BY id") if r["id"] in db.of_inspector()]
        last = con.execute("SELECT coalesce(max(id), 0) FROM sets").fetchone()[0]
        sets = {id: _start_set(con, start, id, subjects) for r in rules for id in (r["set_a"], r["set_b"]) if id}

        def about(r, sets, subjects):
            return r["type"], *(_lines_of(con, sets.get(r[f"set_{side}"]), subjects.get(r[f"subject_{side}"])) for side in "ab")

        same = {table: {row["id"]: row["id"] for row in _rows(con, f"SELECT id FROM {table}")} for table in ("sets", "subjects")}
        there = [about(r, **same) for r in _rows(con, "SELECT * FROM rules")]
        added, moved = [], ""
        for r in rules:
            type, a, b = new = about(r, sets, subjects)
            if new in there or not a or type in check.TWO and not b:  # without sessions it would say nothing
                continue
            id = _start_rule(con, start, r, subjects, sets)
            added.append(id)
            if r["mode"] == "strict" and set(_clashes(con)) - set(before):
                con.execute("UPDATE rules SET mode = 'preferred' WHERE id = ?", [id])
            if r["choice"] == "second":  # the box «في الفترة الأولى» would ask for the opposite
                for line in a & {row[0] for row in con.execute(f"SELECT id FROM lines n WHERE {api.IS_HARD}")}:
                    api.set_hard(con, line, 0)
                    moved = NOT_HARD.format(name=r["set_a"] and con.execute(
                        "SELECT name FROM sets WHERE id = ?", [sets[r["set_a"]]]).fetchone()[0], hard=db.HARD)
    con.execute("""DELETE FROM sets WHERE id > ? AND NOT EXISTS (SELECT 1 FROM rules WHERE sets.id IN (set_a, set_b))""", [last])
    if added and not sure:
        sentences = [f"• {rule['sentence']} ({MODES[rule['mode']]})" for rule in api.rules(con) if rule["id"] in added]
        raise api.Question(INSPECTOR.format(rules="\n".join(sentences)) + moved)
    return {"added": len(added)}


def _start_set(con, start, id, subjects):
    """The set here for this one of the beginning: with its name, else with the same sessions, else a new one."""
    name, = start.execute("SELECT name FROM sets WHERE id = ?", [id]).fetchone()
    here = con.execute("SELECT id FROM sets WHERE name = ?", [name]).fetchone()
    if here:
        return here[0]
    whole = [subjects[row[0]] for row in start.execute("SELECT subject_id FROM members WHERE set_id = ? AND subject_id", [id])
             if row[0] in subjects]
    # The session is the same in every level, also in one that he added.
    sessions = {(subjects.get(n["subject_id"]), n["label"], n["minutes"]) for n in _rows(
        start, f"SELECT n.* FROM lines n JOIN members m ON m.line_id = n.id WHERE m.set_id = {id}")}
    lines = [n["id"] for n in _rows(con, "SELECT * FROM lines WHERE level_id IS NOT NULL")
             if (n["subject_id"], n["label"], n["minutes"]) in sessions]
    made = _insert(con, "sets", {"name": name})
    con.executemany("INSERT INTO members (set_id, subject_id) VALUES (?, ?)", [(made, s) for s in whole])
    con.executemany("INSERT INTO members (set_id, line_id) VALUES (?, ?)", [(made, n) for n in lines])
    for other, in con.execute("SELECT id FROM sets WHERE id < ? ORDER BY id", [made]).fetchall():
        if _lines_of(con, other, None) == _lines_of(con, made, None) != set():
            con.execute("DELETE FROM sets WHERE id = ?", [made])
            return other
    return made


def _reset_members(con, start, sets):
    """The sessions of these sets as in the beginning. A session that the beginning does not know stays where it is."""
    subjects, levels = (_match(con, table, _rows(start, f"SELECT * FROM {table}")) for table in ("subjects", "levels"))
    here = {(n["level_id"], n["subject_id"], n["label"], n["minutes"]): n["id"]
            for n in _rows(con, "SELECT * FROM lines WHERE level_id IS NOT NULL ORDER BY id DESC")}
    known = {n["id"]: here.get((levels.get(n["level_id"]), subjects.get(n["subject_id"]), n["label"], n["minutes"]))
             for n in _rows(start, "SELECT * FROM lines")}
    for first, id in sets.items():
        whole = {subjects.get(row[0]) for row in start.execute("SELECT subject_id FROM members WHERE set_id = ? AND subject_id", [first])} - {None}
        lines = {known[line] for line in _lines_of(start, first, None)} | (_lines_of(con, id, None) - set(known.values()))
        for subject in whole:
            lines -= _lines_of(con, None, subject)
        con.execute("DELETE FROM members WHERE set_id = ?", [id])
        con.executemany("INSERT INTO members (set_id, subject_id) VALUES (?, ?)", [(id, subject) for subject in sorted(whole)])
        con.executemany("INSERT INTO members (set_id, line_id) VALUES (?, ?)", [(id, line) for line in sorted(lines - {None})])


def _reset_school(con, start):
    # What is empty in the beginning is about his school alone: nothing can give it back.
    con.executemany("INSERT OR REPLACE INTO school VALUES (?, ?)",
                    [tuple(row) for row in start.execute("SELECT key, value FROM school WHERE key <> 'year' AND value <> ''")])


PAGES = {"rules": rules, "kinds": kinds, "sets": sets}
ACTIONS = {"season": _season, "reset": _reset, "set": _save_set, "rule": _save_rule, "try-rule": _try_rule,
           "inspector": _inspector}
