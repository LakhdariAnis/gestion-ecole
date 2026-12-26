"""The timetables that he saved under a name: الجداول المحفوظة, on عرض وطباعة.

Opening one puts back the sessions, the locks and the teachers of the groups, as ecole/copies.py takes back the
previous timetable. The school may have changed since: what is gone is left out, and said in a sentence.
"""
import json
from collections import Counter
from contextlib import closing
from datetime import date

from ecole import api, compare, db, sheets

NOTHING = "لا يوجد توقيت لحفظه. الحل: أنشئ التوقيت أولا."
GONE = "هذا الجدول لم يعد موجودا. أعد فتح الصفحة لترى القائمة الحالية."
DELETE = "حذف الجدول المحفوظ «{name}»؟"
OPENED = "✓ تم فتح الجدول «{name}»."
LEFT_OUT = " لم يرجع ما تغير منذ حفظه: {what}. راجع التوقيت، ثم أنشئ الباقي إذا لزم."
GROUPS = "الأفواج: {names}"
TEACHERS = "الأساتذة: {names}"
SESSIONS = "{count} ({names})"


def answer(method, parts, body, sure):
    """GET: {rows: [{id, name, date}], made: there is a timetable, unsaved: and it is under no name}.
    POST {name}: save. PUT <id> {name}: rename. DELETE <id>. POST <id>/open: {sentence}.
    GET <id>/compare: see compare.lines."""
    with closing(db.connect()) as con:
        if (method, parts) == ("GET", []):
            rows = [dict(row) for row in con.execute("SELECT id, name, date FROM saved ORDER BY id DESC")]
            made = bool(con.execute("SELECT 1 FROM sessions").fetchone())
            return {"rows": rows, "made": made,
                    "unsaved": made and not any(_is_now(con, row["id"]) for row in rows)}
        if method == "GET" and parts[1:] == ["compare"]:
            return compare.lines(con, _row(con, parts[0]))
        if method == "POST" and not parts:
            return api.run(_save, con, body, sure)
        action = {("PUT", 1): _rename, ("DELETE", 1): _delete, ("POST", 2): _open}.get((method, len(parts)))
        if not action or parts[1:] not in ([], ["open"]):
            raise api.Refused(404, api.UNKNOWN)
        return api.run(lambda con, body, sure: action(con, _row(con, parts[0]), body, sure), con, body, sure)


def _row(con, id):
    row = con.execute("SELECT * FROM saved WHERE id = ?", [id]).fetchone()
    if not row:
        raise api.Refused(404, GONE)
    return row


def _is_now(con, id):
    """Whether the saved table is the timetable of now, with its locks and teachers."""
    def both(columns, table, where, saved_where="1"):
        return (Counter(map(tuple, con.execute(f"SELECT {columns} FROM {table} WHERE {where}"))),
                Counter(map(tuple, con.execute(f"SELECT {columns} FROM saved_{table} WHERE saved_id = ? AND {saved_where}",
                                               [id]))))

    sessions = both("group_id, line_id, day_id, start, minutes, locked", "sessions", "1")
    links = both("group_id, kind_id, teacher_id", "links", "1", "teacher <> ''")
    return sessions[0] == sessions[1] and links[0] == links[1]


def _save(con, body, sure):
    name = api.cleaned(body, ("name",)).get("name")
    if not con.execute("SELECT 1 FROM sessions").fetchone():
        raise api.Refused(409, NOTHING)
    shown = json.dumps(compare.snapshot(sheets._answer(con)), ensure_ascii=False)
    id = con.execute("INSERT INTO saved (name, date, sheets) VALUES (?, ?, ?)",
                     [name, f"{date.today():%Y-%m-%d}", shown]).lastrowid
    con.execute("""INSERT INTO saved_sessions
        SELECT ?, s.group_id, s.line_id, s.day_id, s.start, s.minutes, s.locked, l.name || ' ' || g.name,
               CASE n.label WHEN '' THEN j.name ELSE n.label END
        FROM sessions s JOIN groups g ON g.id = s.group_id JOIN levels l ON l.id = g.level_id
        JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id""", [id])
    con.execute("""INSERT INTO saved_links
        SELECT ?, g.id, k.id, t.id, coalesce(x.fixed, 0), l.name || ' ' || g.name, coalesce(t.name, '')
        FROM groups g JOIN levels l ON l.id = g.level_id CROSS JOIN kinds k
        LEFT JOIN links x ON x.group_id = g.id AND x.kind_id = k.id LEFT JOIN teachers t ON t.id = x.teacher_id""", [id])
    return {}


def _rename(con, row, body, sure):
    name = api.cleaned(body, ("name",)).get("name")
    con.execute("UPDATE saved SET name = ? WHERE id = ?", [name, row["id"]])
    return {}


def _delete(con, row, body, sure):
    if not sure:
        raise api.Question(DELETE.format(name=row["name"]))
    con.execute("DELETE FROM saved WHERE id = ?", [row["id"]])
    return {}


def _open(con, row, body, sure):
    db.copy("saved")
    groups, teachers, sessions = {}, {}, []  # what is gone, in the order of the table, each name once
    con.execute("DELETE FROM sessions")
    con.execute("DELETE FROM moves")  # the trigger does it only when there were sessions
    # A line that is not of the level of the group any more is gone, also while the file still holds it.
    for s in con.execute("""
            SELECT s.*, n.level_id IS g.level_id AS kept FROM saved_sessions s
            LEFT JOIN groups g ON g.id = s.group_id LEFT JOIN lines n ON n.id = s.line_id
            WHERE s.saved_id = ? ORDER BY s.rowid""", [row["id"]]).fetchall():
        if s["group_id"] is None:
            groups[s["group_title"]] = None
        elif s["line_id"] is None or s["day_id"] is None or not s["kept"]:
            sessions.append(f"{s['subject']} {s['group_title']}")
        else:
            con.execute("INSERT INTO sessions (group_id, line_id, day_id, start, minutes, locked) VALUES (?, ?, ?, ?, ?, ?)",
                        [s[c] for c in ("group_id", "line_id", "day_id", "start", "minutes", "locked")])
    for k in con.execute("""
            SELECT k.*, t.kind_id IS k.kind_id AS kept FROM saved_links k LEFT JOIN teachers t ON t.id = k.teacher_id
            WHERE k.saved_id = ? ORDER BY k.rowid""", [row["id"]]).fetchall():
        if k["group_id"] is None:
            if k["teacher"]:
                groups[k["group_title"]] = None
        elif k["kind_id"] is None:
            continue
        elif not k["teacher"]:
            con.execute("DELETE FROM links WHERE group_id = ? AND kind_id = ?", [k["group_id"], k["kind_id"]])
        elif k["teacher_id"] is None or not k["kept"]:  # the group keeps the teacher that it has now
            teachers[k["teacher"]] = None
        else:
            con.execute("""INSERT INTO links (group_id, kind_id, teacher_id, fixed) VALUES (?, ?, ?, ?)
                           ON CONFLICT DO UPDATE SET teacher_id = excluded.teacher_id, fixed = excluded.fixed""",
                        [k["group_id"], k["kind_id"], k["teacher_id"], k["fixed"]])
    what = [text.format(names="، ".join(names)) for text, names in ((GROUPS, groups), (TEACHERS, teachers)) if names]
    if sessions:
        what.append(SESSIONS.format(count=api.counted(len(sessions), "sessions"),
                                    names="، ".join(dict.fromkeys(sessions))))
    return {"sentence": OPENED.format(name=row["name"]) + (LEFT_OUT.format(what="؛ ".join(what)) if what else "")}
