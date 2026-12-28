"""The pages القواعد، أنواع الأساتذة and معلومات المؤسسة; a new school year; back to the starting values of a page.

A mode, a type and a text of the school are saved as rows by ecole/api.py.
"""
import re
import sqlite3
from collections import Counter
from contextlib import closing

from ecole import api, db
from ecole.sheets import of_name

FREE_DAY = "يوم راحة في الأسبوع {kind}"
FREE_AFTERNOON = "مساء فارغ في الأسبوع {kind}"
NO_HOLES = "ساعات موزعة على الأيام وبلا وقت فارغ {kind}"

SEASON = ("بداية الموسم الدراسي {year}؟ يحذف التوقيت الأسبوعي لكل الأفواج. "
          "يبقى الأساتذة والأفواج والحجرات وكل الإعدادات. تحفظ نسخة من كل شيء قبل ذلك.")
NO_YEAR = "الموسم الدراسي ليس فيه سنة. اكتبه أولا، مثل 2026/2027."
BUSY = "البرنامج ينشئ التوقيت الآن. انتظر حتى ينتهي، أو أوقفه، ثم حاول من جديد."

RESET = {
    "hours": "إعادة المستويات والمواد وكل الحصص إلى القيم الأصلية؟ تضيع تغييراتك في صفحتي المستويات والمواد.",
    "times": "إعادة الأوقات والأيام والدوام إلى القيم الأصلية؟ تضيع تغييراتك في صفحتي أوقات الدراسة والأيام والدوام.",
    "rules": "إعادة القواعد وأنواع الأساتذة إلى القيم الأصلية؟ تضيع تغييراتك في صفحتي القواعد وأنواع الأساتذة.",
    "school": "إعادة معلومات المؤسسة إلى القيم الأصلية؟ تضيع النصوص التي كتبتها. الموسم الدراسي يبقى كما هو.",
}
WHAT_STAYS = " ما أضفته أنت يحذف، إلا إذا كان مستعملا. الأساتذة والأفواج والتوقيت الحالي لا يحذف منها شيء."


def answer(method, parts, body=None, sure=False):
    with closing(db.connect()) as con:
        if method == "GET" and len(parts) == 1 and parts[0] in PAGES:
            return PAGES[parts[0]](con)
        if method != "POST" or len(parts) != 1 or parts[0] not in ACTIONS:
            raise api.Refused(404, api.UNKNOWN)
        api.run(ACTIONS[parts[0]], con, body, sure)
        return {}


def _rows(con, sql):
    return [dict(row) for row in con.execute(sql)]


def rules(con):
    """rules: sentence, mode, and where it is saved: table, id, field; modes: the ones to choose; removable
    subjects: id, name, has_place (whether the first form can still add its rule)"""
    rows = api.rules(con)
    # shortcut: a rule about a set cannot be removed, he could not make it again. Until step 408, which adds rules about sets.
    found = [{"table": "rules", "id": r["id"], "field": "mode", "mode": r["mode"], "sentence": r["sentence"],
              "removable": r["set_a"] is None} for r in rows if r["sentence"]]
    # A teacher with one group works every day, the others have a whole day.
    for k in _rows(con, "SELECT * FROM kinds ORDER BY homeroom, id"):
        for field, sentence in ([("free_afternoon", FREE_AFTERNOON)] if k["homeroom"] else
                                [("free_day", FREE_DAY), ("no_holes", NO_HOLES)]):
            found.append({"table": "kinds", "id": k["id"], "field": field, "mode": k[field],
                          "sentence": sentence.format(kind=of_name(k["name"])), "removable": False})
    for rule in found:  # some empty time always stays: the school has breaks
        rule["modes"] = [mode for mode in ("strict", "preferred", "off") if (rule["field"], mode) != ("no_holes", "strict")]
    placed = {r["subject_a"] for r in rows if (r["type"], r["choice"]) == ("place", "either")}
    return {"rules": found, "subjects": [s | {"has_place": s["id"] in placed}
                                         for s in _rows(con, "SELECT id, name FROM subjects ORDER BY id")]}


def kinds(con):
    rows = _rows(con, """SELECT k.id, k.name, k.homeroom, (SELECT count(*) FROM teachers WHERE kind_id = k.id) AS teachers
                         FROM kinds k ORDER BY k.id""")
    for row in rows:
        n = row["teachers"]
        row["teachers"] = api.counted(n, "teachers") if n else ""
        row["subjects"] = "، ".join(s["name"] for s in con.execute(
            "SELECT name FROM subjects WHERE kind_id = ? ORDER BY id", [row["id"]]))
    return {"rows": rows}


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
    for line in wanted:
        if missing[line]:
            missing[line] -= 1
            api.set_hard(con, _insert(con, "lines", dict(zip(columns, line))), line[-1])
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
    sets = _put_back(con, "sets", _rows(start, "SELECT * FROM sets"))
    con.execute("DELETE FROM rules")
    for r in _rows(start, "SELECT * FROM rules ORDER BY id"):
        here = {side: ids.get(r[side]) for side, ids in (("subject_a", subjects), ("subject_b", subjects),
                                                         ("set_a", sets), ("set_b", sets)) if r[side]}
        if all(here.values()):  # else he removed the subject
            _insert(con, "rules", r | here | {"id": None})


def _reset_school(con, start):
    con.executemany("INSERT OR REPLACE INTO school VALUES (?, ?)",
                    [tuple(row) for row in start.execute("SELECT key, value FROM school WHERE key <> 'year'")])


PAGES = {"rules": rules, "kinds": kinds}
ACTIONS = {"season": _season, "reset": _reset}
