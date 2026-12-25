"""The page النسخ الاحتياطية, the previous timetable, and what to do when the file of the school is broken.

ecole/db.py makes the copies and removes the old ones.
"""
import sqlite3
import traceback
from contextlib import closing
from datetime import datetime

from ecole import api, db

MAX_FILE = 50_000_000  # bytes
TOO_BIG = "هذا الملف كبير جدا، وليس نسخة من هذا البرنامج. اختر الملف الذي حفظته من هذه الصفحة."
WRONG_FILE = "هذا الملف ليس نسخة سليمة من هذا البرنامج. لم يتغير شيء. اختر ملفا آخر حفظته من هذه الصفحة."
NEWER_FILE = "هذه النسخة محفوظة ببرنامج أحدث من هذا. لم يتغير شيء. افتحها بالنسخة الأحدث من البرنامج."
BAD_COPY = "هذه النسخة تالفة ولا يمكن استرجاعها. لم يتغير شيء. اختر نسخة أخرى من القائمة."
GONE = "هذه النسخة لم تعد موجودة. أعد فتح الصفحة لترى القائمة الحالية."

# Why a copy was made. The names are in the names of the files.
REASONS = {
    "day": "أول فتح للبرنامج في اليوم",
    "generate": "قبل إنشاء توقيت جديد",
    "previous": "قبل العودة إلى التوقيت السابق",
    "import": "قبل استيراد الأساتذة من Excel",
    "season": "قبل بداية موسم جديد",
    "reset": "قبل العودة إلى القيم الأصلية",
    "restore": "قبل استرجاع نسخة",
    "open": "قبل فتح نسخة من مكان آخر",
    "saved": "قبل فتح جدول محفوظ",
    "v": "قبل تحديث البرنامج",
}
NEW_TIMETABLE = ("generate", "previous", "restore", "open", "season", "saved")  # after these copies the timetable was another one

RESTORE = "استرجاع نسخة {when}؟ ترجع كل معلومات المدرسة والتوقيت كما كانت في ذلك الوقت."
OPEN = "فتح هذه النسخة ({name}، {year})؟ تأخذ مكان كل المعلومات الحالية والتوقيت."
KEEPS = " تحفظ نسخة من الوضع الحالي قبل ذلك."
PREVIOUS = ("العودة إلى التوقيت الذي كان قبل {when}؟ يرجع التوقيت وحده، ولا تتغير معلومات المدرسة. "
            "التوقيت الحالي يبقى محفوظا في «النسخ الاحتياطية».")
NO_PREVIOUS = "لا يوجد توقيت سابق. افتح الإعدادات ثم «النسخ الاحتياطية» لترى كل النسخ."
CHANGED = ("تغيرت الأفواج أو الأيام أو الحصص منذ ذلك التوقيت، فلا يمكن إرجاعه وحده. "
           "افتح الإعدادات ثم «النسخ الاحتياطية»، واسترجع نسخة كاملة.")
NEW = "البدء بمدرسة جديدة؟ يفتح البرنامج بالقيم الأصلية، بدون معلوماتك السابقة."

# The sessions of a timetable stand on these. When they are the same, it can come back alone.
UNDER_TIMETABLE = (
    "SELECT id, level_id FROM groups ORDER BY id",
    "SELECT id FROM days ORDER BY id",
    "SELECT id FROM subjects ORDER BY id",
    "SELECT id, level_id, subject_id, label, minutes FROM lines WHERE level_id IS NOT NULL ORDER BY id",
)


def start():
    """Before the first page: look at the whole file, and make the copy of the day. Raises db.Broken or db.Newer."""
    file = db.path()
    if file.exists():
        try:
            with closing(sqlite3.connect(file)) as con:
                db.examine(con)
        except db.Empty:
            pass
        except db.Broken:
            _put_aside(file)
            raise
    db.connect().close()
    try:
        today = f"ecole-{datetime.now():%Y-%m-%d}-"
        if not any(f.name.startswith(today) and f.stem.endswith("-day") for f in db.copies()):
            db.copy("day")
    except (OSError, sqlite3.Error):  # a full disk must not keep him from his timetable
        traceback.print_exc()


def _put_aside(file):
    """Keep the damaged file, for someone who may repair it. The journal first: it must never meet another file."""
    for part in (file.with_name(file.name + "-journal"), file):
        if part.exists():
            part.replace(file.with_name(f"broken-{datetime.now():%Y-%m-%d-%H%M%S}{part.name.removeprefix('ecole')}"))


def read(raw):
    """The school of a file, in memory and of the newest version. Raises db.Broken or db.Newer."""
    con = sqlite3.connect(":memory:", autocommit=True)
    try:
        con.row_factory = sqlite3.Row
        con.deserialize(raw)
        db.examine(con)
        db._upgrade(con, first=lambda name: None)
        with closing(db.start_values()) as ours:
            if not _columns(ours) <= _columns(con):
                raise db.Broken("tables or columns are missing")
    except (sqlite3.Error, OverflowError) as error:
        con.close()
        raise db.Broken(str(error)) from error
    except BaseException:
        con.close()
        raise
    return con


def _columns(con):
    return {tuple(row) for row in con.execute("""SELECT m.name, c.name FROM sqlite_master m, pragma_table_info(m.name) c
                                                 WHERE m.type = 'table'""")}


def _is_broken():
    try:
        db.connect().close()
        return False
    except db.Broken:
        return True


def _row(file):
    when = datetime.strptime(file.name[6:23], "%Y-%m-%d-%H%M%S")
    reason = db.COPY.fullmatch(file.name)[2]
    word = next((word for name, word in REASONS.items() if reason.startswith(name)), "")
    return {"file": file.name, "date": f"{when:%Y-%m-%d}", "time": f"{when:%H:%M}", "reason": word}


def _when(file):
    row = _row(file)
    return f"{'/'.join(reversed(row['date'].split('-')))} على {row['time']}"


def _last_good():
    for file in db.copies():
        try:
            read(file.read_bytes()).close()
            return file.name
        except (OSError, db.Broken, db.Newer):
            traceback.print_exc()
    return None


def answer(method, parts, body, sure):
    if (method, parts) == ("GET", []):
        broken = _is_broken()
        return {"broken": broken, "last": _last_good() if broken else None, "rows": [_row(f) for f in db.copies()]}
    if method == "POST" and len(parts) == 1 and parts[0] in ACTIONS:
        return ACTIONS[parts[0]](body, sure)
    raise api.Refused(404, api.UNKNOWN)


def _restore(body, sure):
    name = api.cleaned(body, ("file",)).get("file")
    file = next((f for f in db.copies() if f.name == name), None)
    if not file:
        raise api.Refused(404, GONE)
    try:
        school = read(file.read_bytes())
    except (OSError, db.Broken, db.Newer) as error:
        raise api.Refused(409, BAD_COPY) from error
    with closing(school):
        if not sure:
            raise api.Question(RESTORE.format(when=_when(file)) + KEEPS * (not _is_broken()))
        _replace(school, "restore")
    return {}


def open_file(raw, sure):
    """A file that he saved in another place."""
    try:
        school = read(raw)
    except db.Newer as error:
        raise api.Refused(409, NEWER_FILE) from error
    except db.Broken as error:
        raise api.Refused(409, WRONG_FILE) from error
    with closing(school):
        if not sure:
            texts = dict(school.execute("SELECT key, value FROM school").fetchall())
            question = OPEN.format(name=texts.get("name", ""), year=texts.get("year", ""))
            raise api.Question(question + KEEPS * (not _is_broken()))
        _replace(school, "open")
    return {}


def _new(body, sure):
    """Only when the school is lost: a new one, because he asks for it."""
    if not _is_broken():
        raise api.Refused(404, api.UNKNOWN)
    if not sure:
        raise api.Question(NEW)
    with closing(db.start_values()) as school:
        _replace(school, "")
    return {}


def _replace(school, reason):
    """Put this school in the place of the present one, after a copy of that. All or nothing, as every backup()."""
    if not _is_broken():
        db.copy(reason)
    with closing(sqlite3.connect(db.path())) as con:
        school.backup(con)


def save_elsewhere():
    with closing(db.connect()) as con:
        return con.serialize()


def file_name():
    return f"نسخة_التوقيت_{datetime.now():%Y-%m-%d_%H-%M}.db"


def previous(con):
    """The copy with the timetable before the present one, or None when the last change of it was not a new one."""
    file = next((f for f in db.copies() if db.COPY.fullmatch(f.name)[2] in NEW_TIMETABLE), None)
    if not file or db.COPY.fullmatch(file.name)[2] != "generate" or not con.execute("SELECT 1 FROM sessions").fetchone():
        return None
    try:
        with closing(read(file.read_bytes())) as old:
            return file if old.execute("SELECT 1 FROM sessions").fetchone() else None
    except (OSError, db.Broken, db.Newer):
        return None


def _go_back(body, sure):
    with closing(db.connect()) as con:
        return api.run(_previous_timetable, con, body, sure)


def _previous_timetable(con, body, sure):
    file = previous(con)
    if not file:
        raise api.Refused(409, NO_PREVIOUS)
    with closing(read(file.read_bytes())) as old:
        if any([*map(tuple, con.execute(sql))] != [*map(tuple, old.execute(sql))] for sql in UNDER_TIMETABLE):
            raise api.Refused(409, CHANGED)
        if not sure:
            raise api.Question(PREVIOUS.format(when=_when(file)))
        db.copy("previous")
        con.execute("DELETE FROM sessions")
        con.execute("DELETE FROM lines WHERE level_id IS NULL")
        for table, where in (("lines", "level_id IS NULL"), ("sessions", "1")):
            for row in old.execute(f"SELECT * FROM {table} WHERE {where}"):
                con.execute(f"INSERT INTO {table} ({', '.join(row.keys())}) VALUES ({', '.join('?' * len(row))})", [*row])
    return {}


ACTIONS = {"restore": _restore, "new": _new, "previous": _go_back}
