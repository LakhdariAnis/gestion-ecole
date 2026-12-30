"""The page المستويات: the levels, their weekly sessions, and the times that these must fill. Its rules: ecole/settings.py.

One line, and the name or the switch of a level, are saved as rows by ecole/api.py.
"""
import math
from collections import Counter
from contextlib import closing

from ecole import api, check, db, reasons, settings, wording

COPY = "نسخ الحصص والترتيب والقواعد من {source} إلى {target}؟"
AND_OLD_LINES = " تحذف الحصص الموجودة الآن في {target} مع ترتيبها."
AND_OLD_RULES = "\nلا تبقى في {target} هذه القواعد:\n{rules}"

FITS = "مناسب"
MISSING = "ينقص {hours}"
TOO_MANY = "يزيد {hours}"
NO_TIMES = "بدون أوقات"
DROP_ORDER = "حذف ترتيب «{subject}» في {level}؟ تبقى الحصص، ويصبح البرنامج حرا في ترتيبها."
SUGGEST = "إضافة الترتيب المقترح {level}؟ يمكنك تغييره بعد ذلك. لا يتغير أي ترتيب موجود.\n{orders}"
NOW_OFF = "هذا الترتيب ملغى: البرنامج لا ينظر إليه."
NO_TIMETABLE = "لا يوجد توقيت بعد. يحترم البرنامج الترتيب عندما تنشئ التوقيت."
NOW_KEPT = "التوقيت الحالي يحترمه."
NOW_BROKEN = "التوقيت الحالي يخالفه في {places}."
ARROWS = ("any", "day", "next")
# The same, for the page of the times: there the time is what he changes.
SHORT = "الوقت أقصر من الحصص: {hours}"
LONG = "الوقت أطول من الحصص: {hours}"
SLOW = "إنشاء التوقيت يصبح أبطأ (مرتين إلى 3 مرات)، لأن عدة مستويات فيها حصص مدتها {lengths} دقيقة."
SLOW_FROM = 3  # levels: with 40 and 50 minutes in one or two levels no difference was measured


def answer(method, parts, body=None, sure=False):
    """Every answer is the whole page, after the change."""
    with closing(db.connect()) as con:
        if (method, parts) == ("GET", []):
            return page(con)
        if method != "POST" or len(parts) != 1 or parts[0] not in ACTIONS:
            raise api.Refused(404, api.UNKNOWN)
        added = api.run(ACTIONS[parts[0]], con, body, sure)
        return page(con) | {"added": added}


def page(con):
    """levels: id, name, has_timetable, ready (he has looked at it), total, lines (how many), summary, fits, slow (a sentence, or None),
               shifts: [{name, time, text, of_time (text, for ecole/times.py), fits, used (whether a group has this shift)}]
    rows: the lines of all levels, those of one subject together. subject: only in the first of them.
          hard: whether it is in the set of the hard sessions
    subjects: id, name, color
    orders: see _orders()"""
    def rows(sql):
        return [dict(row) for row in con.execute(sql)]

    levels = rows("SELECT id, name, has_timetable, id IN ready_levels AS ready FROM levels ORDER BY pos, id")
    shifts = rows("SELECT id, name FROM shifts ORDER BY pos, id")
    subjects = rows("SELECT id, name, color FROM subjects ORDER BY id")
    lines = rows(f"""SELECT id, level_id, subject_id, label, minutes, count, {api.IS_HARD} AS hard FROM lines n
                    WHERE level_id IS NOT NULL ORDER BY level_id, subject_id, id""")
    used = {tuple(row) for row in con.execute("SELECT DISTINCT level_id, shift_id FROM groups")}
    times = {(row["level_id"], row["shift_id"]): row["minutes"] for row in con.execute("""
        SELECT b.level_id, b.shift_id, sum(b.end - b.start) AS minutes FROM blocks b
        JOIN days d ON d.id = b.day_id WHERE d.active GROUP BY 1, 2""")}
    names = {s["id"]: s["name"] for s in subjects}

    # The solver counts time in the largest step that divides all times and lengths. Lengths that need a smaller step
    # than the times give it many more places to try.
    step = math.gcd(*(t for b in con.execute("SELECT start, end FROM blocks") for t in b))

    of_subject = {}  # (level, subject) -> its lines
    for n in lines:
        of_subject.setdefault((n["level_id"], n["subject_id"]), []).append(n)
        n["hours"] = api.hours(n["minutes"] * n["count"])
    for (_, subject), some in of_subject.items():
        n = api.counted(sum(n["count"] for n in some), "sessions")
        some[0]["subject"] = f"{names[subject]} ({n}، {api.hours(_minutes(some))})"

    for level in levels:
        mine = [n for n in lines if n["level_id"] == level["id"]]
        total = _minutes(mine)
        level |= {"total": api.hours(total), "lines": len(mine),
                  "summary": f"{api.counted(sum(n['count'] for n in mine), 'sessions')}، المجموع {api.hours(total)}", "shifts": [
            _shift(shift["name"], total, times.get((level["id"], shift["id"]), 0), (level["id"], shift["id"]) in used)
            for shift in shifts]}
        level["uneven"] = sorted({n["minutes"] for n in mine if step and n["minutes"] % step})
        # As the checks before the solver: only the shifts of its groups count.
        count = [s for s in level["shifts"] if s["used"]] or level["shifts"]
        level["fits"] = all(s["fits"] for s in count)
    is_slow = sum(bool(level["uneven"] and level["has_timetable"]) for level in levels) >= SLOW_FROM
    for level in levels:
        uneven = level.pop("uneven")
        level["slow"] = SLOW.format(lengths=" و".join(map(str, uneven))) if is_slow and uneven else None
    return {"levels": levels, "rows": lines, "subjects": subjects, "orders": _orders(con)}


def _orders(con):
    """The orders in the week: level_id, subject_id, mode, boxes: [{arrow (to the next box), lines: one id for each card}],
    now: what the saved timetable says, isKept, problems: what counting proves impossible."""
    found = wording.of_orders(con)
    if not found:
        return []
    has_timetable = con.execute("SELECT 1 FROM sessions").fetchone()
    broken = Counter(b.row for b in check.check(con)) if has_timetable else Counter()
    stops = [r.sentence for r in reasons.find(con) if r.level == "stop"]
    answers = []
    for o in found:
        n = broken["order", o["id"]]
        now = (NOW_OFF if o["mode"] == "off" else NO_TIMETABLE if not has_timetable else
               NOW_BROKEN.format(places=api.counted(n, "places", after_in=True)) if n else NOW_KEPT)
        answers.append({key: o[key] for key in ("level_id", "subject_id", "mode")} | {
            "boxes": [{"arrow": arrow, "lines": [line for line, count in box.items() for _ in range(count)]}
                      for box, arrow in zip(o["boxes"], (*o["arrows"], "any"))],
            "now": now, "isKept": bool(has_timetable) and not n,
            # sentence: the name of the order, which its reasons hold
            "problems": [text for text in stops if o["sentence"] in text] if o["mode"] == "strict" else []})
    return answers


def _arrange(con, body, sure):
    """The order of one subject in one level, as a whole. Without boxes it is removed, after a question."""
    keys = ("level", "subject", "mode", "boxes")
    api.cleaned_keys(body, keys)
    level, subject, mode, boxes = (body.get(key) for key in keys)
    if not (type(level) is int and type(subject) is int and mode in settings.MODES and isinstance(boxes, list)
            and all(isinstance(box, dict) and box.get("arrow") in ARROWS and isinstance(box.get("lines"), list)
                    and box["lines"] and all(type(line) is int for line in box["lines"]) for box in boxes)):
        raise api.Refused(400, api.INCOMPLETE)
    name = _name(con, level)
    have = dict(con.execute("SELECT id, count FROM lines WHERE level_id = ? AND subject_id = ?", [level, subject]).fetchall())
    used = Counter(line for box in boxes for line in box["lines"])
    if not have or any(n > have.get(line, 0) for line, n in used.items()):
        raise api.Refused(409, api.STALE)
    old = con.execute("SELECT 1 FROM orders WHERE level_id = ? AND subject_id = ?", [level, subject]).fetchone()
    if not boxes and old and not sure:
        title, = con.execute("SELECT name FROM subjects WHERE id = ?", [subject]).fetchone()
        raise api.Question(DROP_ORDER.format(subject=title, level=name))
    con.execute("DELETE FROM orders WHERE level_id = ? AND subject_id = ?", [level, subject])
    if not boxes:
        return
    db.put_order(con, level, subject, mode, [(box["arrow"], box["lines"]) for box in boxes])


def _suggest(con, body, sure):
    """The order of the beginning, for the subjects of a level that have none. Returns how many were added."""
    level = api.cleaned(body, ("level",)).get("level")
    name = _name(con, level)
    with closing(db.start_values()) as start:
        orders = [(at, *rest) for at, *rest in settings.starting_orders(con, start) if at == level
                  and not con.execute("SELECT 1 FROM orders WHERE level_id = ? AND subject_id = ?", [level, rest[0]]).fetchone()]
    if orders and not sure:
        labels, subjects = (dict(con.execute(sql).fetchall()) for sql in ("SELECT id, label FROM lines", "SELECT id, name FROM subjects"))
        raise api.Question(SUGGEST.format(level=wording.of_name(name), orders="\n".join(
            f"• {subjects[subject]} ({settings.MODES[mode]}): " + " ← ".join(" و".join(labels[line] or subjects[subject] for line in lines) for _, lines in boxes)
            for _, subject, mode, boxes in orders)))
    for order in orders:
        db.put_order(con, *order)
    return len(orders)


def _minutes(lines):
    return sum(n["minutes"] * n["count"] for n in lines)


def _shift(name, total, time, used):
    def text(less, more):
        return (NO_TIMES if not time else FITS if total == time
                else (less if total < time else more).format(hours=api.hours(abs(time - total))))

    return {"name": name, "time": api.hours(time), "text": text(MISSING, TOO_MANY), "of_time": text(LONG, SHORT), "fits": time > 0 and total == time, "used": used}


def _add_level(con, body, sure):
    """A new level, last, as a copy of another one: its lines, its times, its switch, its rules and its orders. Returns its id."""
    values = api.cleaned(body, ("name", "like"))
    like = values.get("like")
    if like is not None:
        _name(con, like)
    new, = con.execute("""INSERT INTO levels (name, pos, has_timetable) SELECT ?, coalesce(max(pos), 0) + 1,
                          coalesce((SELECT has_timetable FROM levels WHERE id = ?), 1) FROM levels RETURNING id""",
                       [values.get("name"), like]).fetchone()
    _copy_lines(con, like, new)
    con.execute("INSERT INTO rule_levels SELECT rule_id, ? FROM rule_levels WHERE level_id = ?", [new, like])
    con.execute("""INSERT INTO blocks (level_id, shift_id, day_id, period, start, end)
                   SELECT ?, shift_id, day_id, period, start, end FROM blocks WHERE level_id = ? ORDER BY id""", [new, like])
    return new


def _copy(con, body, sure):
    """The lines, the order and the rules of another level in the place of its own."""
    values = api.cleaned(body, ("source", "target"))
    source, target = values.get("source"), values.get("target")
    names = {"source": _name(con, source), "target": _name(con, target)}
    if source == target:
        raise api.Refused(400, api.INCOMPLETE)
    has_lines = con.execute("SELECT 1 FROM lines WHERE level_id = ?", [target]).fetchone()
    lost = settings.leaving(con, source, target)
    if not sure and (has_lines or lost):
        raise api.Question(COPY.format(**names) + (AND_OLD_LINES * bool(has_lines)).format(**names)
                           + api.STAYS * api.in_timetable(con, "level_id = ?", [target])
                           + (AND_OLD_RULES * bool(lost)).format(**names, rules="\n".join(f"• {rule}" for rule in lost)))
    api.remove_lines(con, "level_id = ?", [target])
    _copy_lines(con, source, target)
    settings.copy_rules(con, source, target)


def _copy_lines(con, source, target):
    """The copies are in the same sets of sessions, and in the same order in the week."""
    copy_of = {}
    for id, *line in con.execute("""SELECT id, subject_id, label, minutes, count FROM lines
                                    WHERE level_id = ? ORDER BY id""", [source]).fetchall():
        new, = con.execute("""INSERT INTO lines (level_id, subject_id, label, minutes, count)
                              VALUES (?, ?, ?, ?, ?) RETURNING id""", [target, *line]).fetchone()
        con.execute("INSERT INTO members (set_id, line_id) SELECT set_id, ? FROM members WHERE line_id = ? ORDER BY id", [new, id])
        copy_of[id] = new
    con.execute("DELETE FROM orders WHERE level_id = ?", [target])  # one without boxes may be left
    for id, subject, mode in con.execute("SELECT id, subject_id, mode FROM orders WHERE level_id = ? ORDER BY id", [source]).fetchall():
        order, = con.execute("INSERT INTO orders (level_id, subject_id, mode) VALUES (?, ?, ?) RETURNING id",
                             [target, subject, mode]).fetchone()
        for old, number, arrow in con.execute("SELECT id, number, arrow FROM boxes WHERE order_id = ? ORDER BY number", [id]).fetchall():
            box, = con.execute("INSERT INTO boxes (order_id, number, arrow) VALUES (?, ?, ?) RETURNING id",
                               [order, number, arrow]).fetchone()
            for line, count in con.execute("SELECT line_id, count FROM cards WHERE box_id = ? ORDER BY line_id", [old]).fetchall():
                con.execute("INSERT INTO cards VALUES (?, ?, ?)", [box, copy_of[line], count])


def order(con, table, body):
    """body: the ids of all rows, in their new order."""
    ids = [row["id"] for row in con.execute(f"SELECT id FROM {table}")]
    if not isinstance(body, list) or not all(type(id) is int for id in body) or sorted(body) != sorted(ids):
        raise api.Refused(409, api.STALE)
    con.executemany(f"UPDATE {table} SET pos = ? WHERE id = ?", enumerate(body, 1))


def _name(con, level):
    row = con.execute("SELECT name FROM levels WHERE id = ?", [level]).fetchone()
    if not row:
        raise api.Refused(409, api.STALE)
    return row["name"]


ACTIONS = {"level": _add_level, "copy": _copy, "boxes": _arrange, "suggest": _suggest, "order": lambda con, body, sure: order(con, "levels", body)}
