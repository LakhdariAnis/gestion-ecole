"""Reading and saving the data of the pages. Every refusal is a sentence in Arabic for the director."""
import re
import sqlite3
from contextlib import closing

from ecole import db

# The tables a page may read and change. The timetable is not here: it changes only under the rules of the solver.
TABLES = ("school", "days", "kinds", "subjects", "pairs", "levels", "lines", "shifts", "blocks", "rooms",
          "groups", "teachers", "links")

UNKNOWN = "هذا الطلب غير معروف. ارجع إلى الصفحة الرئيسية ثم حاول من جديد."
INCOMPLETE = "بعض المعلومات ناقصة أو غير صحيحة. راجعها ثم احفظ من جديد."
GONE = "هذا العنصر لم يعد موجودا. أعد فتح الصفحة لترى القائمة الحالية."
STALE = "أحد اختياراتك لم يعد موجودا. أعد فتح الصفحة ثم اختر من جديد."
TEACHER_KIND = "لا يمكن تغيير نوع هذا الأستاذ لأن له {n}. اختر أستاذا آخر مكانه أولا."

# What the database says when it refuses a value, and what the director reads.
REFUSED = (
    (r"trim\(name\)|NOT NULL.*\.name$", "الاسم فارغ. اكتب الاسم ثم احفظ من جديد."),
    (r"UNIQUE.*\.name$", "هذا الاسم موجود من قبل. اكتب اسما آخر."),
    (r"pairs_once", "توجد قاعدة لهاتين المادتين من قبل. غيّر القاعدة الموجودة."),
    (r"subject_a <> subject_b", "اخترت المادة نفسها مرتين. اختر مادتين مختلفتين."),
    (r"blocks overlap", "هذا الوقت يتداخل مع وقت آخر في اليوم نفسه. غيّر البداية أو النهاية."),
    (r"start < end", "وقت النهاية قبل وقت البداية. غيّر أحدهما."),
    (r"(minutes|count|max_per_day) > 0", "العدد يجب أن يكون أكبر من 0. اكتب عددا آخر."),
)

# Who uses a row that cannot be deleted: (table, column, sentence).
IN_USE = {
    "levels": [("groups", "level_id", "لا يمكن حذف هذا المستوى لأن فيه {n}. احذف الأفواج أولا.")],
    "shifts": [("groups", "shift_id", "لا يمكن حذف هذا الدوام لأن فيه {n}. اختر دواما آخر مكانه أولا.")],
    "rooms": [("groups", "room_id", "لا يمكن حذف هذه الحجرة لأن فيها {n}. اختر حجرة أخرى مكانها أولا.")],
    "teachers": [("links", "teacher_id", "لا يمكن حذف هذا الأستاذ لأن له {n}. اختر أستاذا آخر مكانه أولا.")],
    "kinds": [("teachers", "kind_id", "لا يمكن حذف هذا النوع لأن فيه {n}. غيّر نوع الأساتذة أولا."),
              ("subjects", "kind_id", "لا يمكن حذف هذا النوع لأن له {n}. اختر نوعا آخر مكانه أولا.")],
    "subjects": [("lines", "subject_id",
                  "لا يمكن حذف هذه المادة لأن لها حصصا في بعض المستويات. احذف هذه الحصص أولا.")],
    "days": [("blocks", "day_id", "لا يمكن حذف هذا اليوم لأن فيه أوقات دراسة. احذف أوقاته أولا."),
             ("teachers", "free_day_id", "لا يمكن حذف هذا اليوم لأنه يوم راحة لبعض الأساتذة. غيّر يوم راحتهم أولا."),
             ("sessions", "day_id", "لا يمكن حذف هذا اليوم لأن فيه حصصا في التوقيت الحالي. احذف التوقيت أولا.")],
    "lines": [("sessions", "line_id", "لا يمكن حذف هذه الحصة لأنها في التوقيت الحالي. احذف التوقيت أولا.")],
}

# One, two, one and two after "لأن فيه", 3 to 10, 11 to 99, round hundreds.
NOUNS = {
    "groups": ("فوج واحد", "فوجان", "فوجا واحدا", "فوجين", "أفواج", "فوجا", "فوج"),
    "teachers": ("أستاذ واحد", "أستاذان", "أستاذا واحدا", "أستاذين", "أساتذة", "أستاذا", "أستاذ"),
    "rooms": ("حجرة واحدة", "حجرتان", "حجرة واحدة", "حجرتين", "حجرات", "حجرة", "حجرة"),
    "subjects": ("مادة واحدة", "مادتان", "مادة واحدة", "مادتين", "مواد", "مادة", "مادة"),
    "sessions": ("حصة واحدة", "حصتان", "حصة واحدة", "حصتين", "حصص", "حصة", "حصة"),
    "days": ("يوم واحد", "يومان", "يوما واحدا", "يومين", "أيام", "يوما", "يوم"),
    "seconds": ("ثانية واحدة", "ثانيتان", "ثانية واحدة", "ثانيتين", "ثوان", "ثانية", "ثانية"),
}
NOUNS["links"] = NOUNS["groups"]


class Refused(Exception):
    def __init__(self, status, sentence):
        super().__init__(sentence)
        self.status = status


def counted(n, noun, after_in=False):
    """A number with its noun, as Arabic counts: فوجان، 4 أفواج، 24 فوجا."""
    one, two, one_in, two_in, few, many, hundred = NOUNS[noun]
    if n == 1:
        return one_in if after_in else one
    if n == 2:
        return two_in if after_in else two
    rest = n % 100
    return f"{n} {few if n == 0 or 3 <= rest <= 10 else many if rest > 10 else hundred}"


def answer(method, parts, body=None):
    """Answer /api/<table> and /api/<table>/<id>. The id of a row with two keys is written 5-2."""
    with closing(db.connect()) as con, con:
        if method == "GET" and parts == ["home"]:
            return home(con)
        table, *row_id = parts
        if table not in TABLES or len(row_id) != (method in ("PUT", "DELETE")):
            raise Refused(404, UNKNOWN)
        info = con.execute(f'PRAGMA table_info("{table}")').fetchall()
        columns = [c["name"] for c in info]
        keys = [c["name"] for c in sorted(info, key=lambda c: c["pk"]) if c["pk"]]
        if method == "GET":
            order = ["pos"] * ("pos" in columns) + keys
            return [dict(row) for row in con.execute(f'SELECT * FROM "{table}" ORDER BY {", ".join(order)}')]

        where = " AND ".join(f'"{key}" = ?' for key in keys)
        ids = row_id[0].split("-", len(keys) - 1) if row_id else []
        if row_id and len(ids) != len(keys):
            raise Refused(404, GONE)
        if method == "DELETE":
            return _delete(con, table, where, ids)

        values = _values(body, columns)
        if method == "POST":
            names = ", ".join(f'"{name}"' for name in values)
            sql = f'INSERT INTO "{table}" ({names}) VALUES ({", ".join("?" * len(values))}) RETURNING *'
        else:
            # A page may send back a whole row: its keys only say which row it is.
            values = {name: value for name, value in values.items() if name not in keys}
            if not values:
                raise Refused(400, INCOMPLETE)
            sql = f'UPDATE "{table}" SET {", ".join(f'"{name}" = ?' for name in values)} WHERE {where} RETURNING *'
        try:
            rows = con.execute(sql, [*values.values(), *ids]).fetchall()
        except sqlite3.IntegrityError as error:
            raise Refused(409, _why(con, table, ids, values, str(error))) from error
        except (OverflowError, UnicodeError) as error:
            raise Refused(400, INCOMPLETE) from error
        if not rows:
            raise Refused(404, GONE)
        return dict(rows[0])


def _values(body, columns):
    if not isinstance(body, dict) or not body or not body.keys() <= set(columns):
        raise Refused(400, INCOMPLETE)
    if not all(value is None or isinstance(value, (str, int, float)) for value in body.values()):
        raise Refused(400, INCOMPLETE)
    return {name: value.strip() if isinstance(value, str) else value for name, value in body.items()}


def _delete(con, table, where, ids):
    try:
        found = con.execute(f'DELETE FROM "{table}" WHERE {where}', ids).rowcount
    except sqlite3.IntegrityError as error:
        for user, column, sentence in IN_USE.get(table, ()):
            n = con.execute(f'SELECT count(*) FROM "{user}" WHERE "{column}" = ?', ids).fetchone()[0]
            if n:
                text = sentence.format(n=counted(n, user, True)) if "{n}" in sentence else sentence
                raise Refused(409, text) from error
        raise
    if not found:
        raise Refused(404, GONE)
    return {}


def _why(con, table, ids, values, error):
    if "FOREIGN KEY" in error:
        if table == "teachers" and ids and "kind_id" in values:
            groups = con.execute("SELECT count(*) FROM links WHERE teacher_id = ? AND kind_id <> ?",
                                 [*ids, values["kind_id"]]).fetchone()[0]
            if groups:
                return TEACHER_KIND.format(n=counted(groups, "groups", True))
        return STALE
    return next((sentence for pattern, sentence in REFUSED if re.search(pattern, error)), INCOMPLETE)


def home(con):
    def one(sql):
        return con.execute(sql).fetchone()[0]

    school = dict(con.execute("SELECT key, value FROM school").fetchall())
    counts = {table: one(f'SELECT count(*) FROM "{table}"') for table in ("teachers", "groups", "rooms")}
    return {
        "name": school.get("name", ""),
        "year": school.get("year", ""),
        "counts": {table: counted(n, table) for table, n in counts.items()},
        "next": _next(one, counts),
    }


def _next(one, counts):
    """The one thing to do now, in the order of the work."""
    if not counts["groups"]:
        return "لا توجد أفواج. اضغط على «الأفواج» وأضفها."
    if not counts["teachers"]:
        return "لا يوجد أساتذة. اضغط على «الأساتذة» وأضفهم."
    if not counts["rooms"]:
        return "لا توجد حجرات. اضغط على «الحجرات» وأضفها."
    no_room = one("SELECT count(*) FROM groups WHERE room_id IS NULL")
    if no_room:
        return f"{counted(no_room, 'groups')} بدون حجرة. اضغط على «توزيع الأساتذة والحجرات»."
    # A group needs a teacher, and one for each type of teacher among its subjects.
    no_teacher = one("""
        SELECT count(*) FROM groups g WHERE NOT EXISTS (SELECT 1 FROM links WHERE group_id = g.id) OR EXISTS (
            SELECT 1 FROM lines n JOIN subjects s ON s.id = n.subject_id WHERE n.level_id = g.level_id
            AND NOT EXISTS (SELECT 1 FROM links k WHERE k.group_id = g.id AND k.kind_id = s.kind_id))""")
    if no_teacher:
        return f"{counted(no_teacher, 'groups')} ينقصها أستاذ. اضغط على «توزيع الأساتذة والحجرات»."
    no_timetable = one("""
        SELECT count(*) FROM groups g JOIN levels l ON l.id = g.level_id
        WHERE l.has_timetable AND NOT EXISTS (SELECT 1 FROM sessions WHERE group_id = g.id)""")
    if no_timetable:
        return f"{counted(no_timetable, 'groups')} بدون توقيت. اضغط على «إنشاء التوقيت»."
    return "التوقيت جاهز. اضغط على «عرض وطباعة»."
