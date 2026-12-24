"""The pages الأوقات and الأيام والدوام: when each day starts, stops and has its break.

The page shows the blocks of a day as one row: a first period, a second one, and one break inside one of them.
Blocks that such a row cannot show are only shown as text, and stay as they are until he writes other times.
The names of days and shifts, and whether a day is a study day, are saved as rows by ecole/api.py.
"""
from collections import defaultdict
from contextlib import closing
from itertools import groupby, pairwise

from ecole import api, db, hours, reasons
from ecole.reasons import clock

PARTS = ("morning", "break", "afternoon")
FROM_TO = "من {} إلى {}"
LAST = 24 * 60

NOT_A_STEP = f"الوقت يجب أن يكون من مضاعفات {api.STEP} دقائق."
NOT_CHOSEN = "{day}: اختر وقت البداية ووقت النهاية."
BACKWARDS = "{day}: نهاية {part} يجب أن تكون بعد بدايتها. غيّر أحد الوقتين."
CROSSED = "{day}: الفترة المسائية تبدأ قبل نهاية الفترة الصباحية. غيّر أحد الوقتين."
BREAK_OUTSIDE = "{day}: الاستراحة يجب أن تكون داخل إحدى الفترتين، لا في أولها ولا في آخرها. غيّر وقتها."
OF_PART = {"morning": "الفترة الصباحية", "break": "الاستراحة", "afternoon": "الفترة المسائية"}

REPLACE = "أوقات يوم {day} ({level}) لا تظهر كاملة في هذا الجدول: {times}. هل تريد حذفها وكتابة أوقات أخرى مكانها؟"
NOT_CHOSEN_COPY = "اختر الأيام والمستويات التي تنسخ إليها."
NOTHING_ELSE = "اختر يوما آخر أو مستوى آخر."
NOTHING_TO_COPY = "اختر ما تريد نسخه: الفترة الصباحية أو المسائية."
COPY_CROSSED = "لم ينسخ شيء، لأن الفترتين تتداخلان يوم {day} ({level}). انسخ الفترتين معا، أو غيّر أوقات هذا اليوم أولا."
NOT_CHOSEN_MOVE = "اختر الدوام والمستويات."
OUT_OF_DAY = "لم يتغير شيء، لأن بعض الأوقات تخرج من اليوم (من 0:00 إلى 24:00). اختر مدة أقصر."


def answer(method, parts, body=None, sure=False):
    """Every answer is the whole page, after the change."""
    with closing(db.connect()) as con:
        if method == "GET" and parts in ([], ["days"], ["shifts"]):
            return (lists if parts else page)(con)
        if method != "POST" or len(parts) != 1 or parts[0] not in ACTIONS:
            raise api.Refused(404, api.UNKNOWN)
        api.run(ACTIONS[parts[0]], con, body, sure)
        return lists(con) if parts == ["order"] else page(con)


def page(con):
    """levels: as in hours.page(): their total, and the time of each shift
    shifts, days (only study days): id, name
    rows: level_id, shift_id, day_id, morning, break, afternoon (each [start, end] or None), hours,
          other: the times as text if a row cannot show them, else None. A day without times has no row
    messages: the groups that are in one room at the same time"""
    days = [dict(row) for row in con.execute("SELECT id, name FROM days WHERE active ORDER BY pos, id")]
    names = {day["id"]: day["name"] for day in days}
    rows = []
    for (level, shift, day), blocks in _all(con).items():
        if day in names:
            row = _row(blocks)
            rows.append({"level_id": level, "shift_id": shift, "day_id": day, **(row or dict.fromkeys(PARTS)),
                         "hours": api.hours(sum(end - start for _, start, end in blocks)),
                         "other": None if row else _text(blocks)})
    return {"levels": hours.page(con)["levels"], "days": days, "rows": rows,
            "shifts": [dict(row) for row in con.execute("SELECT id, name FROM shifts ORDER BY pos, id")],
            "messages": [r.sentence for r in reasons.shared_rooms(con)]}


def lists(con):
    """The page الأيام والدوام. messages: what a day that is switched off leads to."""
    shifts = [dict(row) for row in con.execute("""
        SELECT s.id, s.name, count(g.id) AS n FROM shifts s LEFT JOIN groups g ON g.shift_id = s.id
        GROUP BY s.id ORDER BY s.pos, s.id""")]
    for shift in shifts:
        n = shift.pop("n")
        shift["groups"] = api.counted(n, "groups") if n else ""
    return {"days": [dict(row) for row in con.execute("SELECT id, name, active FROM days ORDER BY pos, id")],
            "shifts": shifts, "messages": [r.sentence for r in reasons.find(con) if r.page == "days"]}


def _all(con, where="1", ids=()):
    """{(level, shift, day): [(period, start, end)]}"""
    found = defaultdict(list)
    for b in con.execute(f"SELECT * FROM blocks WHERE {where} ORDER BY level_id, shift_id, day_id, start", ids):
        found[b["level_id"], b["shift_id"], b["day_id"]].append((b["period"], b["start"], b["end"]))
    return found


def _row(blocks):
    """The parts of a day, or None if they would not give back the same blocks."""
    periods = [[b[1:] for b in some] for _, some in groupby(blocks, key=lambda b: b[0])]
    breaks = [[a[1], b[0]] for some in periods for a, b in pairwise(some)]
    ends = [[some[0][0], some[-1][1]] for some in periods]
    row = dict(zip(PARTS, ((ends + [None])[0], (breaks + [None])[0], (ends + [None, None])[1])))
    return row if _blocks(row) == blocks else None


def _blocks(row):
    blocks = []
    pause = row["break"]
    for period, (start, end) in enumerate((row[part] for part in ("morning", "afternoon") if row[part]), 1):
        if pause and start < pause[0] < pause[1] < end:
            blocks += [(period, start, pause[0]), (period, pause[1], end)]
        else:
            blocks.append((period, start, end))
    return blocks


def _text(blocks):
    """من 8:00 إلى 9:00 ومن 9:10 إلى 10:00، من 13:00 إلى 15:00: a comma between two periods."""
    return "، ".join(" و".join(FROM_TO.format(clock(start), clock(end)) for _, start, end in some)
                     for _, some in groupby(blocks, key=lambda b: b[0]))


def _write(con, key, blocks):
    con.execute("DELETE FROM blocks WHERE level_id = ? AND shift_id = ? AND day_id = ?", key)
    con.executemany("INSERT INTO blocks (level_id, shift_id, day_id, period, start, end) VALUES (?, ?, ?, ?, ?, ?)",
                    [(*key, *b) for b in blocks])


def _ask_replace(con, key, blocks):
    level, _, day = key
    raise api.Question(REPLACE.format(day=_name(con, "days", day), level=_name(con, "levels", level), times=_text(blocks)))


def _day(con, body, sure):
    """One row of the table. All parts empty: no study on this day."""
    if not isinstance(body, dict) or body.keys() != {"level_id", "shift_id", "day_id", *PARTS}:
        raise api.Refused(400, api.INCOMPLETE)
    key = tuple(body[name] for name in ("level_id", "shift_id", "day_id"))
    row = {part: body[part] for part in PARTS}
    if not all(type(id) is int for id in key) or not all(
            times is None or isinstance(times, list) and len(times) == 2
            and all(t is None or type(t) is int and 0 <= t <= LAST for t in times) for times in row.values()):
        raise api.Refused(400, api.INCOMPLETE)
    day = [_name(con, table, id) for table, id in zip(("levels", "shifts", "days"), key)][-1]
    _refuse_row(day, row)
    old, new = _all(con, "level_id = ? AND shift_id = ? AND day_id = ?", key)[key], _blocks(row)
    if old == new:
        return
    if old and not _row(old) and not sure:
        _ask_replace(con, key, old)
    _write(con, key, new)


def _refuse_row(day, row):
    for part, times in row.items():
        if times is None:
            continue
        start, end = times
        if start is None or end is None:
            raise api.Refused(409, NOT_CHOSEN.format(day=day))
        if start % api.STEP or end % api.STEP:
            raise api.Refused(409, NOT_A_STEP)
        if start >= end:
            raise api.Refused(409, BACKWARDS.format(day=day, part=OF_PART[part]))
    morning, pause, afternoon = (row[part] for part in PARTS)
    if morning and afternoon and morning[1] > afternoon[0]:
        raise api.Refused(409, CROSSED.format(day=day))
    if pause and not any(p and p[0] < pause[0] and pause[1] < p[1] for p in (morning, afternoon)):
        raise api.Refused(409, BREAK_OUTSIDE.format(day=day))


def _copy(con, body, sure):
    """The times of one day to other days and levels of the same shift.

    first, second: whether to copy the first period, and what comes after it; what is not copied stays."""
    if not isinstance(body, dict) or body.keys() != {"level_id", "shift_id", "day_id", "days", "levels", "first", "second"}:
        raise api.Refused(400, api.INCOMPLETE)
    level, shift, day = source = tuple(body[name] for name in ("level_id", "shift_id", "day_id"))
    if not all(type(id) is int for id in source):
        raise api.Refused(400, api.INCOMPLETE)
    if not body["first"] and not body["second"]:
        raise api.Refused(409, NOTHING_TO_COPY)
    targets = [(to, shift, on) for to in _ids(con, "levels", body["levels"], NOT_CHOSEN_COPY)
               for on in _ids(con, "days", body["days"], NOT_CHOSEN_COPY) if (to, on) != (level, day)]
    if not targets:
        raise api.Refused(409, NOTHING_ELSE)
    every = _all(con, "shift_id = ?", [shift])

    def part(key, is_first):
        blocks = every.get(key, [])
        return [b for b in blocks if (b[0] == blocks[0][0]) == is_first]

    for key in targets:
        old = every.get(key, [])
        new = [b for is_first, wanted in ((True, body["first"]), (False, body["second"]))
               for b in part(source if wanted else key, is_first)]
        if new and new[0][0] != 1:  # only a second period: now it is the first
            new = [(period - new[0][0] + 1, start, end) for period, start, end in new]
        if new == old:
            continue
        if any(a[2] > b[1] for a, b in pairwise(new)):
            raise api.Refused(409, COPY_CROSSED.format(day=_name(con, "days", key[2]), level=_name(con, "levels", key[0])))
        if old and not _row(old) and not sure:
            _ask_replace(con, key, old)
        _write(con, key, new)


def _move(con, body, sure):
    """All times of these shifts and levels later, or earlier: every day, also one that is switched off."""
    if not isinstance(body, dict) or body.keys() != {"minutes", "shifts", "levels"} or type(body["minutes"]) is not int:
        raise api.Refused(400, api.INCOMPLETE)
    minutes = body["minutes"]
    if minutes % api.STEP:
        raise api.Refused(409, NOT_A_STEP)
    shifts, levels = (_ids(con, table, body[table], NOT_CHOSEN_MOVE) for table in ("shifts", "levels"))
    # In this order no block meets the old times of the next one.
    blocks = [b for b in con.execute(f"SELECT * FROM blocks ORDER BY start {'DESC' if minutes > 0 else ''}")
              if b["shift_id"] in shifts and b["level_id"] in levels]
    if any(b["start"] + minutes < 0 or b["end"] + minutes > LAST for b in blocks):
        raise api.Refused(409, OUT_OF_DAY)
    con.executemany("UPDATE blocks SET start = start + ?1, end = end + ?1 WHERE id = ?2", [(minutes, b["id"]) for b in blocks])


def _ids(con, table, ids, empty):
    if not isinstance(ids, list) or not all(type(id) is int for id in ids):
        raise api.Refused(400, api.INCOMPLETE)
    if not ids:
        raise api.Refused(409, empty)
    if not set(ids) <= {row["id"] for row in con.execute(f"SELECT id FROM {table}")}:
        raise api.Refused(409, api.STALE)
    return list(dict.fromkeys(ids))


def _name(con, table, id):
    row = con.execute(f"SELECT name FROM {table} WHERE id = ?", [id]).fetchone()
    if not row:
        raise api.Refused(409, api.STALE)
    return row["name"]


ACTIONS = {"day": _day, "copy": _copy, "move": _move, "order": lambda con, body, sure: hours.order(con, "days", body)}
