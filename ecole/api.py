"""Reading and saving the data of the pages. Every refusal is a sentence in Arabic for the director."""
import re
import sqlite3
from collections import defaultdict
from contextlib import closing

from ecole import db, wording
from ecole.check import SCHOOL_RULES, School, check, free_afternoons, uses_of_teachers

# The tables a page may read and change. The timetable is not here: it changes only under the rules of the solver.
TABLES = ("school", "days", "kinds", "subjects", "sets", "rules", "levels", "lines", "shifts", "blocks",
          "rooms", "groups", "teachers", "links", "busy")

UNKNOWN = "هذا الطلب غير معروف. ارجع إلى الصفحة الرئيسية ثم حاول من جديد."
INCOMPLETE = "بعض المعلومات ناقصة أو غير صحيحة. راجعها ثم احفظ من جديد."
GONE = "هذا العنصر لم يعد موجودا. أعد فتح الصفحة لترى القائمة الحالية."
DISK_FULL = "القرص ممتلئ، فلم يحفظ شيء. الحل: احذف من الحاسوب ملفات لا تحتاجها، ثم حاول من جديد."
READ_ONLY = ("لا يمكن الحفظ في مجلد البرنامج. الحل: أغلق البرنامج، وانقل المجلد gestion-ecole كاملا إلى سطح المكتب، "
             "ثم افتحه من هناك.")
NOT_WRITTEN = {"full": DISK_FULL, "read_only": READ_ONLY}  # see db.not_written()
STALE = "أحد اختياراتك لم يعد موجودا. أعد فتح الصفحة ثم اختر من جديد."

# Questions before a change that takes something away.
REMOVE = "حذف {name}؟"
REMOVE_GROUP = "حذف فوج {name}؟"
AND_TIMETABLE = " يحذف معه توقيته الأسبوعي."
CHANGE_KIND = "تغيير نوع {name}؟"
REMOVE_LINE = "حذف حصة «{name}» من {level}؟"
AND_ITS_LINES = " تحذف معه حصصه وأوقاته."
AND_ITS_TIMES = " تحذف معه أوقاته."
REMOVE_RULE = "حذف القاعدة: {rule}؟"
REMOVE_SET = "حذف مجموعة الحصص «{name}»؟ الحصص نفسها تبقى في المستويات."
AND_ONE_RULE = " تحذف معها القاعدة التي تستعملها:\n{rules}"
AND_RULES = " تحذف معها القواعد التي تستعملها:\n{rules}"
AND_ITS_RULES = " تحذف معها قاعدتها مع: {names}."
STAYS = " التوقيت الحالي يبقى كما هو حتى تنشئ توقيتا جديدا."
DAY_OFF = "إيقاف الدراسة يوم {name}؟ تبقى أوقاته محفوظة، وترجع إذا أرجعته يوم دراسة."
SAME_NAME = "يوجد أستاذ آخر باسم {name}. هل تريد الاسم نفسه لشخصين؟"

# What loses a removed teacher or room: (the groups, how to free them, sentence).
FREED = {
    "teachers": ("JOIN links k ON k.group_id = g.id WHERE k.teacher_id = ?",
                 "DELETE FROM links WHERE teacher_id = ?", " يبقى بدون هذا الأستاذ: {groups}."),
    "rooms": ("WHERE g.room_id = ?",
              "UPDATE groups SET room_id = NULL, room_fixed = 0 WHERE room_id = ?", " يبقى بدون حجرة: {groups}."),
}

# After a move by hand that he insisted on, or when a rule became strict since.
RULES_BROKEN = ("التوقيت يخالف قواعد المدرسة في {places}. الحل: انقل حصصا في صفحة «عرض وطباعة»، "
                "أو أنشئ التوقيت من جديد.")

NAMED = 4  # the home page names the groups up to this many

NO_SCHOOL_NAME = "اسم المؤسسة فارغ. اكتبه ثم احفظ من جديد."
SECONDS = range(10, 3601)
NOT_SECONDS = f"المدة يجب أن تكون من {SECONDS[0]} إلى {SECONDS[-1]} ثانية."
LAST_HOMEROOM = "يجب أن يبقى نوع واحد على الأقل لكل أستاذ منه فوج واحد، لأنه يدرّس كل ما ليس له أستاذ خاص."

SAME_RULE = "توجد هذه القاعدة من قبل. غيّر القاعدة الموجودة."

KEEP_HARD = (f"«{db.HARD}» هي مجموعة الخانة «في الفترة الأولى» في صفحة المستويات، فلا يتغير اسمها ولا تحذف. "
             "يمكنك أن تغيّر ما فيها، أو أن تجعل قاعدتها «ملغاة» في صفحة القواعد.")

# Whether a line n is in the set of the hard sessions.
IS_HARD = f"""EXISTS (SELECT 1 FROM members m JOIN sets s ON s.id = m.set_id
    WHERE s.name = '{db.HARD}' AND (m.line_id = n.id OR m.subject_id = n.subject_id))"""

STEP = 5  # minutes
NOT_A_STEP = "المدة يجب أن تكون من مضاعفات 5 دقائق، مثل 30 أو 45 أو 60."
TOO_DARK = "هذا اللون غامق، والكتابة فوقه لا تقرأ جيدا. اختر لونا فاتحا."
LIGHT = 140  # of 255: the least light of a colour that has text on it
SUBJECT_IN_TIMETABLE = "لا يمكن حذف هذه المادة لأنها في التوقيت الحالي. أنشئ توقيتا جديدا أولا."

# What the database says when it refuses a value, and what the director reads.
REFUSED = (
    (r"trim\(name\)|NOT NULL.*\.name$", "الاسم فارغ. اكتب الاسم ثم احفظ من جديد."),
    (r"UNIQUE.*\.name$", "هذا الاسم موجود من قبل. اكتب اسما آخر."),
    (r"subject_a <> subject_b", "اخترت المادة نفسها مرتين. اختر مادتين مختلفتين."),
    (r"blocks overlap", "هذا الوقت يتداخل مع وقت آخر في اليوم نفسه. غيّر البداية أو النهاية."),
    (r"start < end", "وقت النهاية قبل وقت البداية. غيّر أحدهما."),
    (r"(minutes|count|max_per_day) > 0|(INTEGER column|NOT NULL.*) \w+\.(minutes|count|max_per_day)$",
     "العدد يجب أن يكون أكبر من 0. اكتب عددا آخر."),
)

# Who uses a row that cannot be deleted: (table, column, sentence).
IN_USE = {
    "levels": [("groups", "level_id", "لا يمكن حذف هذا المستوى لأن فيه {n}. احذف الأفواج أولا.")],
    "shifts": [("groups", "shift_id", "لا يمكن حذف هذا الدوام لأن فيه {n}. اختر دواما آخر مكانه أولا.")],
    "kinds": [("teachers", "kind_id", "لا يمكن حذف هذا النوع لأن فيه {n}. غيّر نوع الأساتذة أولا."),
              ("subjects", "kind_id", "لا يمكن حذف هذا النوع لأن له {n}. اختر نوعا آخر مكانه أولا.")],
    "subjects": [("lines", "subject_id",
                  "لا يمكن حذف هذه المادة لأن لها حصصا في بعض المستويات. احذف هذه الحصص أولا.")],
    "days": [("blocks", "day_id", "لا يمكن حذف هذا اليوم لأن له أوقات دراسة. أوقف الدراسة فيه بدلا من حذفه."),
             ("teachers", "free_day_id", "لا يمكن حذف هذا اليوم لأنه يوم راحة لبعض الأساتذة. غيّر يوم راحتهم أولا."),
             ("rule_days", "day_id", "لا يمكن حذف هذا اليوم لأن بعض القواعد تستعمله. غيّر هذه القواعد أولا."),
             ("sessions", "day_id", "لا يمكن حذف هذا اليوم لأن فيه حصصا في التوقيت الحالي. أوقف الدراسة فيه بدلا من حذفه.")],
}

# One, two, one and two after "لأن فيه", 3 to 10, 11 to 99, round hundreds.
NOUNS = {
    "groups": ("فوج واحد", "فوجان", "فوجا واحدا", "فوجين", "أفواج", "فوجا", "فوج"),
    "teachers": ("أستاذ واحد", "أستاذان", "أستاذا واحدا", "أستاذين", "أساتذة", "أستاذا", "أستاذ"),
    "rooms": ("حجرة واحدة", "حجرتان", "حجرة واحدة", "حجرتين", "حجرات", "حجرة", "حجرة"),
    "subjects": ("مادة واحدة", "مادتان", "مادة واحدة", "مادتين", "مواد", "مادة", "مادة"),
    "sessions": ("حصة واحدة", "حصتان", "حصة واحدة", "حصتين", "حصص", "حصة", "حصة"),
    "places": ("موضع واحد", "موضعان", "موضع واحد", "موضعين", "مواضع", "موضعا", "موضع"),
    "days": ("يوم واحد", "يومان", "يوما واحدا", "يومين", "أيام", "يوما", "يوم"),
    "seconds": ("ثانية واحدة", "ثانيتان", "ثانية واحدة", "ثانيتين", "ثوان", "ثانية", "ثانية"),
}


class Refused(Exception):
    key = "error"

    def __init__(self, status, sentence):
        super().__init__(sentence)
        self.status = status


class Question(Refused):
    """Nothing is saved yet: the page asks, and sends the same call again if the answer is yes."""
    key = "question"

    def __init__(self, sentence):
        super().__init__(409, sentence)


def counted(n, noun, after_in=False):
    """A number with its noun, as Arabic counts: فوجان، 4 أفواج، 24 فوجا."""
    one, two, one_in, two_in, few, many, hundred = NOUNS[noun]
    if n == 1:
        return one_in if after_in else one
    if n == 2:
        return two_in if after_in else two
    rest = n % 100
    return f"{n} {few if n == 0 or 3 <= rest <= 10 else many if rest > 10 else hundred}"


def hours(minutes):
    """As on the sheets: 22 سا و30 د."""
    whole, rest = divmod(minutes, 60)
    return " و".join([f"{whole} سا"] * (whole > 0 or not rest) + [f"{rest} د"] * (rest > 0))


def answer(method, parts, body=None, sure=False):
    """Answer /api/<table> and /api/<table>/<id>. The id of a row with two keys is written 5-2.

    sure: the director said yes to the Question that the same call gave before."""
    with closing(db.connect()) as con, con:
        if method == "GET" and parts == ["home"]:
            return home(con)
        if method == "GET" and len(parts) == 2 and parts[0] == "list" and parts[1] in LISTS:
            return LISTS[parts[1]](con)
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
            if table == "sets":
                keep_hard(con, *ids)
            question = None if sure else _question(con, table, ids)
            if table in FREED:
                con.execute(FREED[table][1], ids)
            done = _delete(con, table, where, ids)
            if question:  # only now, so that he is not asked about what is then refused; this undoes the change
                raise Question(question)
            return done

        values = cleaned(body, [*columns, "hard"] if table == "lines" else columns)
        hard = values.pop("hard", None) if table == "lines" else None
        if hard not in (None, 0, 1):
            raise Refused(400, INCOMPLETE)
        _refuse_values(table, values, ids)
        if table == "school" and values.get("value") == "":
            _first_word(values, ids)
        if table == "kinds" and values.get("homeroom"):  # its group studies every day
            values["free_day"] = values["no_holes"] = "off"
        elif table == "kinds" and "homeroom" in values:
            values["free_afternoon"] = "off"
            values.setdefault("no_holes", "preferred")
        if table == "sets" and method == "PUT" and "name" in values:
            keep_hard(con, *ids, values["name"])
        if table == "rules" and method == "POST":
            _refuse_same_rule(con, values)
        if table == "teachers":
            if not sure:
                _ask_same_name(con, ids, values)
            if con.execute("SELECT 1 FROM kinds WHERE id = ? AND free_day = 'off'", [values.get("kind_id")]).fetchone():
                values["free_day_id"] = None
        if table == "days" and method == "PUT" and values.get("active") == 0 and not sure:
            _ask_day_off(con, ids)
        if method == "POST":
            if "pos" in columns and "pos" not in values:  # last
                values["pos"] = con.execute(f'SELECT coalesce(max(pos), 0) + 1 FROM "{table}"').fetchone()[0]
            names = ", ".join(f'"{name}"' for name in values)
            sql = f'INSERT INTO "{table}" ({names}) VALUES ({", ".join("?" * len(values))}) RETURNING *'
        else:
            # A page may send back a whole row: its keys only say which row it is.
            values = {name: value for name, value in values.items() if name not in keys}
            if not values and hard is None:
                raise Refused(400, INCOMPLETE)
            if table == "teachers":
                _change_kind(con, ids, values, sure)
            sql = f'UPDATE "{table}" SET {", ".join(f'"{name}" = ?' for name in values) or "id = id"} WHERE {where} RETURNING *'
        try:
            rows = con.execute(sql, [*values.values(), *ids]).fetchall()
        except sqlite3.IntegrityError as error:
            raise Refused(409, why(str(error))) from error
        except (OverflowError, UnicodeError) as error:
            raise Refused(400, INCOMPLETE) from error
        if not rows:
            raise Refused(404, GONE)
        if table == "kinds":
            _keep_homeroom(con)
        if table == "lines" and method == "POST":
            _join_sets(con, rows[0]["id"])
        if hard is not None:
            set_hard(con, rows[0]["id"], hard)
        return dict(rows[0])


def keep_hard(con, id, name=None):
    """The page hours finds the set of the hard sessions by its name. name: the new one, None: it is deleted."""
    if name != db.HARD and con.execute("SELECT 1 FROM sets WHERE id = ? AND name = ?", [id, db.HARD]).fetchone():
        raise Refused(409, KEEP_HARD)


def _join_sets(con, line):
    """A set is the same for all levels: a new line is in the sets that have this session in all other levels."""
    same = """FROM lines n JOIN lines x USING (subject_id, label, minutes) LEFT JOIN members m ON m.line_id = x.id AND m.set_id = s.id
              WHERE n.id = :line AND x.id <> n.id AND x.level_id IS NOT NULL"""
    con.execute(f"""INSERT INTO members (set_id, line_id) SELECT s.id, :line FROM sets s
                    WHERE EXISTS (SELECT 1 {same}) AND NOT EXISTS (SELECT 1 {same} AND m.id IS NULL)""", {"line": line})


def set_hard(con, line, hard):
    """Put a line into the set of the hard sessions, or take it out."""
    if hard == con.execute(f"SELECT {IS_HARD} FROM lines n WHERE id = ?", [line]).fetchone()[0]:
        return
    con.execute("INSERT OR IGNORE INTO sets (name) VALUES (?)", [db.HARD])
    of, = con.execute("SELECT id FROM sets WHERE name = ?", [db.HARD]).fetchone()
    if hard:
        con.execute("INSERT INTO members (set_id, line_id) VALUES (?, ?)", [of, line])
        return
    # When the whole subject is in the set, its other lines stay there.
    subject, = con.execute("SELECT subject_id FROM lines WHERE id = ?", [line]).fetchone()
    if con.execute("DELETE FROM members WHERE set_id = ? AND subject_id = ?", [of, subject]).rowcount:
        con.execute("INSERT OR IGNORE INTO members (set_id, line_id) SELECT ?, id FROM lines WHERE subject_id = ? AND level_id",
                    [of, subject])
    con.execute("DELETE FROM members WHERE set_id = ? AND line_id = ?", [of, line])


def rules(con):
    """The rows of the table rules, with a and b: the names of its sets or subjects, and the sentence for him."""
    sentences = wording.of_school(con)
    found = _rows(con, """SELECT r.*, coalesce(x.name, a.name) AS a, coalesce(y.name, b.name) AS b FROM rules r
                          LEFT JOIN sets x ON x.id = r.set_a LEFT JOIN subjects a ON a.id = r.subject_a
                          LEFT JOIN sets y ON y.id = r.set_b LEFT JOIN subjects b ON b.id = r.subject_b ORDER BY r.id""")
    for r in found:
        r["sentence"] = sentences[r["id"]]
    return found


def _refuse_same_rule(con, values):
    """The same type about the same subjects, for all levels."""
    a, b = values.get("subject_a"), values.get("subject_b")
    turned = values.get("type") in ("not_same_day", "not_next_day")  # A and B can change places
    if con.execute("""SELECT 1 FROM rules WHERE type = ? AND choice = ? AND all_levels AND set_a IS ? AND set_b IS ?
                      AND (subject_a IS ? AND subject_b IS ? OR ? AND subject_a IS ? AND subject_b IS ?)""",
                   [values.get("type"), values.get("choice", ""), values.get("set_a"), values.get("set_b"),
                    a, b, turned, b, a]).fetchone():
        raise Refused(409, SAME_RULE)


def run(action, con, body, sure):
    """Do all of an action of a page, or nothing."""
    try:
        with con:
            con.execute("BEGIN IMMEDIATE")
            return action(con, body, sure)
    except sqlite3.IntegrityError as error:
        raise Refused(409, why(str(error))) from error
    except (sqlite3.ProgrammingError, OverflowError, UnicodeError) as error:
        raise Refused(400, INCOMPLETE) from error


def cleaned_keys(body, keys):
    if not isinstance(body, dict) or not body or not body.keys() <= set(keys):
        raise Refused(400, INCOMPLETE)
    return body


def cleaned(body, columns):
    cleaned_keys(body, columns)
    if not all(value is None or isinstance(value, (str, int, float)) for value in body.values()):
        raise Refused(400, INCOMPLETE)
    return {name: " ".join(value.split()) if isinstance(value, str) else value for name, value in body.items()}


def _refuse_values(table, values, ids):
    """What the database would take, but is wrong."""
    if table == "school":
        key, value = values.get("key", *ids), values.get("value")
        if key == "name" and value == "":
            raise Refused(409, NO_SCHOOL_NAME)
        if key == "solver_seconds" and not (re.fullmatch("[0-9]{1,9}", str(value)) and int(value) in SECONDS):
            raise Refused(409, NOT_SECONDS)
    minutes, color = values.get("minutes"), str(values.get("color"))
    if table == "lines" and isinstance(minutes, int) and minutes % STEP:
        raise Refused(409, NOT_A_STEP)
    if table == "subjects" and re.fullmatch("#[0-9A-Fa-f]{6}", color):
        red, green, blue = bytes.fromhex(color[1:])
        if 0.299 * red + 0.587 * green + 0.114 * blue < LIGHT:
            raise Refused(409, TOO_DARK)


def _first_word(values, ids):
    """An empty word of the printed sheet puts the first one back."""
    key = str(values.get("key", *ids))
    if key.startswith("word_"):
        with closing(db.start_values()) as start:
            row = start.execute("SELECT value FROM school WHERE key = ?", [key]).fetchone()
        values["value"] = row["value"] if row else ""


def _titles(con, rest, ids=()):
    """The groups with their level, in the order of the school: السنة الأولى أ."""
    return [row[0] for row in con.execute(f"""SELECT l.name || ' ' || g.name FROM groups g
        JOIN levels l ON l.id = g.level_id {rest} ORDER BY l.pos, g.id""", ids)]


def _lost(con, table, ids):
    groups = _titles(con, FREED[table][0], ids)
    return FREED[table][2].format(groups="، ".join(groups)) if groups else ""


def _question(con, table, ids):
    """What to ask before the row is deleted, or None."""
    if table == "groups":
        for name in _titles(con, "WHERE g.id = ?", ids):
            timetable = con.execute("SELECT 1 FROM sessions WHERE group_id = ?", ids).fetchone()
            return REMOVE_GROUP.format(name=name) + AND_TIMETABLE * bool(timetable)
    elif table == "lines":
        for row in con.execute("""SELECT CASE n.label WHEN '' THEN s.name ELSE n.label END AS name, l.name AS level
                                  FROM lines n JOIN subjects s ON s.id = n.subject_id JOIN levels l ON l.id = n.level_id
                                  WHERE n.id = ?""", ids):
            return REMOVE_LINE.format(**row) + STAYS * in_timetable(con, "id = ?", ids)
    elif table == "rules":
        for rule in rules(con):
            if str(rule["id"]) == ids[0]:
                return REMOVE_RULE.format(rule=rule["sentence"])
    elif table == "sets":
        for row in con.execute("SELECT id, name FROM sets WHERE id = ?", ids):
            lost = [rule["sentence"] for rule in rules(con) if row["id"] in (rule["set_a"], rule["set_b"])]
            return REMOVE_SET.format(**row) + (AND_ONE_RULE if len(lost) == 1 else AND_RULES if lost else "").format(rules="\n".join(lost))
    elif table in (*FREED, "levels", "subjects", "shifts", "days", "kinds"):
        for row in con.execute(f'SELECT name FROM "{table}" WHERE id = ?', ids):
            lost = {"levels": AND_ITS_LINES, "shifts": AND_ITS_TIMES, "days": "", "kinds": ""}.get(table)
            if lost is None:
                lost = _lost(con, table, ids) if table in FREED else _lost_rules(con, ids)
            return REMOVE.format(name=row["name"]) + lost
    return None


def _lost_rules(con, ids):
    """The rules about this subject and another one, or a set."""
    names = dict.fromkeys(name for rule in rules(con) if rule["b"] for side, name in (("a", rule["b"]), ("b", rule["a"]))
                          if str(rule[f"subject_{side}"]) == str(ids[0]))
    return AND_ITS_RULES.format(names="، ".join(names)) if names else ""


def in_timetable(con, where, ids):
    """Whether the saved timetable has sessions of these lines."""
    return bool(con.execute(f"SELECT 1 FROM sessions WHERE line_id IN (SELECT id FROM lines WHERE {where})", ids).fetchone())


def remove_lines(con, where, ids):
    """The saved timetable keeps its sessions: their lines only leave the level. Returns how many lines are gone."""
    kept = con.execute(f"""UPDATE lines SET level_id = NULL
                           WHERE {where} AND level_id IS NOT NULL AND id IN (SELECT line_id FROM sessions)""", ids)
    con.execute("DELETE FROM members WHERE line_id IN (SELECT id FROM lines WHERE level_id IS NULL)")
    return kept.rowcount + con.execute(f"DELETE FROM lines WHERE {where} AND level_id IS NOT NULL", ids).rowcount


def _change_kind(con, ids, values, sure):
    """Another type of teacher: the groups have to find another teacher."""
    old = con.execute("SELECT name, kind_id FROM teachers WHERE id = ?", ids).fetchone()
    if not old or values.get("kind_id", old["kind_id"]) == old["kind_id"]:
        return
    lost = _lost(con, "teachers", ids)
    if lost and not sure:
        raise Question(CHANGE_KIND.format(name=old["name"]) + lost)
    con.execute(FREED["teachers"][1], ids)


def _ask_same_name(con, ids, values):
    """Two people can have one name, but more often it is the same person twice."""
    same = [str(row["id"]) for row in con.execute("SELECT id FROM teachers WHERE name = ?", [values.get("name")])]
    if same and not (ids and ids[0] in same):
        raise Question(SAME_NAME.format(name=values["name"]))


def _ask_day_off(con, ids):
    for row in con.execute("SELECT name FROM days WHERE id = ? AND active", ids):
        in_use = con.execute("SELECT 1 FROM sessions WHERE day_id = ?", ids).fetchone()
        raise Question(DAY_OFF.format(name=row["name"]) + STAYS * bool(in_use))


def _delete(con, table, where, ids):
    try:
        found = (remove_lines(con, where, ids) if table == "lines"
                 else con.execute(f'DELETE FROM "{table}" WHERE {where}', ids).rowcount)
    except sqlite3.IntegrityError as error:
        if table == "subjects" and not con.execute("SELECT 1 FROM lines WHERE subject_id = ? AND level_id", ids).fetchone():
            raise Refused(409, SUBJECT_IN_TIMETABLE) from error
        for user, column, sentence in IN_USE.get(table, ()):
            n = con.execute(f'SELECT count(*) FROM "{user}" WHERE "{column}" = ?', ids).fetchone()[0]
            if n:
                text = sentence.format(n=counted(n, user, True)) if "{n}" in sentence else sentence
                raise Refused(409, text) from error
        raise
    if not found:
        raise Refused(404, GONE)
    if table == "kinds":
        _keep_homeroom(con)
    return {}


def _keep_homeroom(con):
    if not con.execute("SELECT 1 FROM kinds WHERE homeroom").fetchone():
        raise Refused(409, LAST_HOMEROOM)


def why(error):
    if "FOREIGN KEY" in error:
        return STALE
    return next((sentence for pattern, sentence in REFUSED if re.search(pattern, error)), INCOMPLETE)


def _rows(con, sql):
    return [dict(row) for row in con.execute(sql)]


def _teachers(con):
    rows = _rows(con, "SELECT id, name, kind_id, free_day_id FROM teachers ORDER BY kind_id, id")
    links = _rows(con, """
        SELECT k.teacher_id, l.name || ' ' || g.name AS title, (
            SELECT coalesce(sum(n.minutes * n.count), 0) FROM lines n JOIN subjects s ON s.id = n.subject_id
            WHERE n.level_id = g.level_id AND s.kind_id = k.kind_id AND l.has_timetable) AS minutes
        FROM links k JOIN groups g ON g.id = k.group_id JOIN levels l ON l.id = g.level_id ORDER BY l.pos, g.id""")
    for row in rows:
        mine = [link for link in links if link["teacher_id"] == row["id"]]
        row["groups"] = [link["title"] for link in mine]
        minutes = sum(link["minutes"] for link in mine)
        # A teacher of preschool works, but the program does not know the hours: 0 would be wrong.
        row["hours"] = hours(minutes) if minutes or not mine else ""
    _add_afternoons(con, rows)
    busy = {row[0] for row in con.execute("SELECT b.teacher_id FROM busy b JOIN days d ON d.id = b.day_id WHERE d.active")}
    for row in rows:
        row["busy"] = row["id"] in busy
    # The sign of a type is that of its first subject: mark, a letter, and color.
    kinds = _rows(con, """
        SELECT k.*, coalesce(substr(coalesce(nullif(s.short, ''), s.name), 1, 1), '') AS mark, coalesce(s.color, '#ffffff') AS color
        FROM kinds k LEFT JOIN subjects s ON s.id = (SELECT min(id) FROM subjects WHERE kind_id = k.id) ORDER BY k.id""")
    return {"rows": rows, "kinds": kinds,
            "days": _rows(con, """SELECT id, name FROM days
                                  WHERE active OR id IN (SELECT free_day_id FROM teachers) ORDER BY pos""")}


def _add_afternoons(con, rows):
    """afternoon: the days with an empty one, for a type with this rule. None: not known before the timetable is made."""
    school, work, unknown = School(con), defaultdict(list), set()
    for id, group in school.groups.items():
        if school.sessions[id]:
            uses = uses_of_teachers(school, group, school.sessions[id])
        else:  # no timetable, or not yet: the teacher is there all the time
            times = [(day, b["start"], b["end"], "") for day, some in school.blocks[id].items() for b in some]
            teachers = [t for (g, _), t in school.links.items() if g == id]
            uses = [(t, time) for t in teachers for time in times]
            if group["has_timetable"]:
                unknown.update(teachers)
        for teacher, use in uses:
            work[teacher].append(use)
    for row in rows:
        id = row["id"]
        row["afternoon"] = None
        if work[id] and school.teachers[id]["free_afternoon"] != "off" and school.afternoon is not None:
            days = free_afternoons(school, work[id])
            if days or id not in unknown:
                row["afternoon"] = [school.names[d] for d in days]


def _groups(con):
    return {"rows": _rows(con, """
                SELECT g.id, g.level_id, g.name, g.shift_id, r.name AS room, (
                    SELECT group_concat(t.name, '، ') FROM links k JOIN kinds ON kinds.id = k.kind_id
                    JOIN teachers t ON t.id = k.teacher_id WHERE k.group_id = g.id AND kinds.homeroom) AS teacher
                FROM groups g JOIN levels l ON l.id = g.level_id LEFT JOIN rooms r ON r.id = g.room_id
                ORDER BY l.pos, g.id"""),
            "levels": _rows(con, "SELECT id, name FROM levels ORDER BY pos"),
            "shifts": _rows(con, "SELECT id, name FROM shifts ORDER BY pos"),
            "homeroom": " / ".join(k["name"] for k in con.execute("SELECT name FROM kinds WHERE homeroom ORDER BY id"))}


def _rooms(con):
    rows = _rows(con, "SELECT id, name FROM rooms ORDER BY id")
    for row in rows:
        row["groups"] = _titles(con, FREED["rooms"][0], [row["id"]])
    return {"rows": rows}


def _subjects(con):
    return {"rows": _rows(con, "SELECT * FROM subjects ORDER BY id"),
            "kinds": _rows(con, "SELECT id, name FROM kinds ORDER BY id")}


# What the pages of the same name show, in one call.
LISTS = {"teachers": _teachers, "groups": _groups, "rooms": _rooms, "subjects": _subjects}


def home(con):
    def one(sql):
        return con.execute(sql).fetchone()[0]

    school = dict(con.execute("SELECT key, value FROM school").fetchall())
    counts = {table: one(f'SELECT count(*) FROM "{table}"') for table in ("teachers", "groups", "rooms")}
    return {
        "name": school.get("name", ""),
        "year": school.get("year", ""),
        "counts": {table: counted(n, table) for table, n in counts.items()},
        **dict(zip(("next", "page"), _next(con, one, counts))),
        "week": _week(con),
    }


def _week(con):
    """The timetable of the first group, as a picture for the home page: for each day [{start, minutes, color}]."""
    days = {}
    for s in con.execute("""
            SELECT s.day_id, s.start, s.minutes, j.color FROM sessions s JOIN days d ON d.id = s.day_id
            JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id
            WHERE d.active AND s.group_id = (SELECT min(group_id) FROM sessions) ORDER BY d.pos, d.id, s.start"""):
        days.setdefault(s["day_id"], []).append({"start": s["start"], "minutes": s["minutes"], "color": s["color"]})
    return [*days.values()]


def _next(con, one, counts):
    """The one thing to do now, in the order of the work, and the page for it."""
    if not counts["groups"]:
        return "لا توجد أفواج. اضغط على «الأفواج» وأضفها.", "groups"
    if not counts["teachers"]:
        return "لا يوجد أساتذة. اضغط على «الأساتذة» وأضفهم.", "teachers"
    if not counts["rooms"]:
        return "لا توجد حجرات. اضغط على «الحجرات» وأضفها.", "rooms"
    # A group needs a teacher, and one for each type of teacher among its subjects.
    no_teacher = _titles(con, """
        WHERE NOT EXISTS (SELECT 1 FROM links WHERE group_id = g.id) OR l.has_timetable AND EXISTS (
            SELECT 1 FROM lines n JOIN subjects s ON s.id = n.subject_id WHERE n.level_id = g.level_id
            AND NOT EXISTS (SELECT 1 FROM links k WHERE k.group_id = g.id AND k.kind_id = s.kind_id))""")
    missing = []
    for groups, text in ((_titles(con, "WHERE g.room_id IS NULL"), "بدون حجرة"),
                         (no_teacher, {1: "ينقصه أستاذ", 2: "ينقصهما أستاذ"}.get(len(no_teacher), "ينقصها أستاذ"))):
        if groups:
            names = f" ({'، '.join(groups)})" if len(groups) <= NAMED else ""
            missing.append(f"{counted(len(groups), 'groups')} {text}{names}")
    if missing:
        return f"{'، و'.join(missing)}. اضغط على «توزيع الأساتذة والحجرات».", "links"
    no_timetable = one("""
        SELECT count(*) FROM groups g JOIN levels l ON l.id = g.level_id
        WHERE l.has_timetable AND NOT EXISTS (SELECT 1 FROM sessions WHERE group_id = g.id)""")
    if no_timetable:
        return f"{counted(no_timetable, 'groups')} بدون توقيت. اضغط على «إنشاء التوقيت».", "generate"
    broken = [b for b in check(con) if b.mode == "strict"]
    if broken and only_school_rules(broken):
        return rules_broken(broken), "sheets"
    if broken:
        return f"{_outdated(con, [b.group for b in broken])} لم يعد يوافق معلومات المدرسة. اضغط على «إنشاء التوقيت».", "generate"
    return "التوقيت جاهز. اضغط على «عرض وطباعة».", "sheets"


def only_school_rules(broken):
    return all(b.rule in SCHOOL_RULES for b in broken if b.mode == "strict")


def rules_broken(broken):
    return RULES_BROKEN.format(places=counted(sum(b.mode == "strict" for b in broken), "places", after_in=True))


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
