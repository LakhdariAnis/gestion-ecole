"""The page توزيع الأساتذة والحجرات: the shift, the room and the teachers of every group, and the proposal for them.

A box that he changes himself is saved as a row of groups or links, by ecole/api.py.
"""
import sqlite3
from contextlib import closing

from ecole import api, assign, db, reasons

CHANGED = "تغيرت المعلومات بعد إظهار الاقتراح، ولم يحفظ شيء. اطلب الاقتراح من جديد."


def answer(method, parts, body=None):
    with closing(db.connect()) as con:
        if (method, parts) == ("GET", []):
            return page(con)
        if (method, parts) == ("GET", ["proposal"]):
            return propose(con)
        if (method, parts) == ("POST", ["proposal"]):
            return save(con, body)
    raise api.Refused(404, api.UNKNOWN)


def page(con):
    """kinds: the types of teachers, those with one group each first
    teachers: id, name, kind_id, hours
    rows: id, title, shift_id, room_id, fixed (the room), clash (the groups that have school at the same time),
          teachers: {kind_id: {id, fixed}}, id is None when nobody is chosen; no key: the level does not need this type
    messages: what does not fit, and the groups to change
    """
    def rows(sql):
        return [dict(row) for row in con.execute(sql)]

    kinds = rows("SELECT id, name, homeroom FROM kinds ORDER BY homeroom DESC, id")
    needs = {(n["level_id"], n["kind_id"]) for n in rows(
        """SELECT DISTINCT n.level_id, s.kind_id FROM lines n JOIN subjects s ON s.id = n.subject_id
           JOIN levels l ON l.id = n.level_id WHERE l.has_timetable""")}
    homeroom = [k["id"] for k in kinds if k["homeroom"]]
    links = {(k["group_id"], k["kind_id"]): k for k in rows("SELECT * FROM links")}
    clash = {}
    for a, b in con.execute("""
            WITH used AS (SELECT DISTINCT level_id, shift_id FROM groups),
                 times AS (SELECT b.* FROM blocks b JOIN used USING (level_id, shift_id)
                           JOIN days d ON d.id = b.day_id WHERE d.active),
                 both AS (SELECT DISTINCT a.level_id AS la, a.shift_id AS sa, b.level_id AS lb, b.shift_id AS sb
                          FROM times a JOIN times b ON b.day_id = a.day_id AND a.start < b.end AND b.start < a.end)
            SELECT a.id, b.id FROM groups a JOIN both ON a.level_id = la AND a.shift_id = sa
            JOIN groups b ON b.level_id = lb AND b.shift_id = sb WHERE a.id <> b.id ORDER BY b.id"""):
        clash.setdefault(a, []).append(b)
    groups = rows("""SELECT g.id, g.level_id, l.name || ' ' || g.name AS title, g.shift_id, g.room_id,
                            g.room_fixed AND g.room_id IS NOT NULL AS fixed
                     FROM groups g JOIN levels l ON l.id = g.level_id ORDER BY l.pos, g.id""")
    for g in groups:
        level = g.pop("level_id")
        g["clash"] = clash.get(g["id"], [])
        # As in assign.py: a level without any hours, like preschool, needs one homeroom teacher.
        alone = not any((level, k) in needs or (g["id"], k) in links for k in homeroom)
        g["teachers"] = {}
        for k in kinds:
            link = links.get((g["id"], k["id"]))
            if link or (level, k["id"]) in needs or alone and homeroom[:1] == [k["id"]]:
                g["teachers"][k["id"]] = {"id": link and link["teacher_id"], "fixed": link["fixed"] if link else 0}
    return {
        "kinds": kinds,
        "shifts": rows("SELECT id, name FROM shifts ORDER BY pos"),
        "rooms": rows("SELECT id, name FROM rooms ORDER BY id"),
        "teachers": [{key: t[key] for key in ("id", "name", "kind_id", "hours")}
                     for t in api.LISTS["teachers"](con)["rows"]],
        "rows": groups,
        "messages": [r._asdict() for r in reasons.find(con) if r.groups],
    }


def propose(con):
    """What the proposal changes, found on a copy of the database, so nothing is saved.

    changes: group_id, kind_id (None: the room), old and new (ids, None: empty)
    messages: what will still not fit. advice: the first of them, when rooms are missing, else None"""
    with closing(sqlite3.connect(":memory:")) as copy:
        con.backup(copy)
        copy.row_factory = sqlite3.Row
        rooms = assign.assign(copy, save=True)["rooms"]
        before, after = page(con), page(copy)
    changes = []
    for old, new in zip(before["rows"], after["rows"]):
        cells = [(None, old["room_id"], new["room_id"])]
        # A type that the group does not need any more is only in the old row.
        cells += [(k, cell["id"], new["teachers"].get(k, {"id": None})["id"]) for k, cell in old["teachers"].items()]
        changes += [{"group_id": old["id"], "kind_id": k, "old": a, "new": b} for k, a, b in cells if a != b]
    messages, advice = [m["sentence"] for m in after["messages"]], None
    if rooms["message"]:
        # The message can leave out which half of a double shift, but with the wrong half the rooms are still missing.
        titles = {}
        for c in rooms["changes"] or ():
            titles.setdefault(c["shift_id"], []).append(c["title"])
        names = "، و".join(f"{'، '.join(titles[s['id']])} إلى «{s['name']}»" for s in before["shifts"] if s["id"] in titles)
        advice = rooms["message"] + f" مثلا: {names}." * bool(names)
        messages.insert(0, advice)
    return {"changes": changes, "messages": messages, "advice": advice}


def save(con, changes):
    """Save the changes of propose() as they were shown, all or none."""
    if not isinstance(changes, list) or not all(
            isinstance(c, dict) and c.keys() == {"group_id", "kind_id", "old", "new"}
            and all(value is None or type(value) is int for value in c.values()) for c in changes):
        raise api.Refused(400, api.INCOMPLETE)
    try:
        with con:
            for c in changes:
                if c["kind_id"] is None:
                    done = con.execute("""UPDATE groups SET room_id = :new, room_fixed = 0 WHERE id = :group_id
                                          AND room_id IS :old AND NOT (room_fixed AND room_id IS NOT NULL)""", c).rowcount == 1
                else:
                    gone = con.execute("""DELETE FROM links WHERE group_id = :group_id AND kind_id = :kind_id
                                          AND teacher_id = :old AND NOT fixed""", c).rowcount
                    done = gone == (c["old"] is not None)
                    if c["new"] is not None:
                        con.execute("""INSERT INTO links (group_id, kind_id, teacher_id)
                                       VALUES (:group_id, :kind_id, :new)""", c)
                if not done:
                    raise api.Refused(409, CHANGED)
    except (sqlite3.IntegrityError, OverflowError) as error:
        raise api.Refused(409, CHANGED) from error
    return page(con)
