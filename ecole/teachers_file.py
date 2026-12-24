"""The teachers of an Excel file: find their names and types, and save them, all or none."""
import re
import unicodedata
from contextlib import closing
from io import BytesIO

from ecole import api, db

MAX_FILE = 5_000_000  # bytes
# shortcut: later rows and columns are not read; raise it if a list of teachers is ever that long.
MOST_ROWS, MOST_COLUMNS = 2000, 40

OLD_EXCEL = "افتح الملف في Excel واحفظه بصيغة xlsx ثم أعد المحاولة."
LOCKED = "هذا الملف محمي بكلمة سر. افتحه في Excel، احذف كلمة السر واحفظه، ثم أعد المحاولة."
NOT_EXCEL = "هذا الملف ليس ملف Excel، أو هو تالف. اختر ملفا ينتهي اسمه بـ xlsx."
EMPTY = "لا توجد أسماء في هذا الملف. اختر ملفا آخر."
CHANGED = "تغيرت قائمة الأساتذة بعد فتح الملف، ولم يحفظ شيء. اختر الملف من جديد."

# Titles of columns, as plain() writes them.
LAST, FIRST = r"\b(?:و?(?:ال)?لقب|noms?)\b", r"\b(?:و?(?:ال)?اسم|prenoms?)\b"
PERSON = r"^(?:(?:ال)?(?:استاذ|اساتذه|معلم|معلمين|معلمون)|اسماء (?:ال)?(?:اساتذه|معلمين)|enseignants?)$"
KIND = r"\b(?:ال)?(?:نوع|ماده|تخصص|اختصاص|صفه)\b|\b(?:matiere|specialite|type)\b"
# Lines above and below a list.
NOT_A_NAME = (r"\b(?:ال)?(?:قائمه|مدرسه|موسسه|وزاره|مديريه|جمهوريه|موسم|ابتداييه|مجموع|توقيع|مدير)\b"
              r"|\b(?:liste|ecole|total)\b|^مثال")
EXAMPLE = "مثال: "


def plain(text):
    """One writing for letters that are written in several ways: أ إ آ, ى, ة, tachkil, é."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if unicodedata.category(c) not in ("Mn", "Cf"))
    text = text.casefold().replace("ـ", "").replace("ى", "ي").replace("ة", "ه").replace("(ه)", "")
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def name_key(name):
    return plain(name).replace(" ", "")


def _words(text):
    """Without الـ and أستاذ, and with the و of "and" as a word of its own."""
    text = re.sub(r"\b(و?)ال(?=\w\w)", r"\1", plain(text))
    text = re.sub(r"\bو(?=\w{3})", "و ", text)
    return re.sub(r"\b(?:استاذ|استاذه|معلم|معلمه)\b", " ", text).split()


def _kind_finder(con):
    """A function that gives the id of the type that a text means, or None."""
    phrases = [(k["id"], text) for k in con.execute("SELECT * FROM kinds") for text in (k["name"], *k["words"].split("،"))]
    phrases += [(s["kind_id"], text) for s in con.execute("SELECT * FROM subjects") for text in (s["name"], s["short"])]
    phrases = [(kind, words) for kind, text in phrases if (words := _words(text))]

    def find(text):
        words = _words(text)
        found = {kind for kind, phrase in phrases if "".join(phrase) == "".join(words)}
        if not found:
            found = {kind for kind, phrase in phrases if f" {' '.join(phrase)} " in f" {' '.join(words)} "}
        return found.pop() if len(found) == 1 else None

    return find


def _text(value):
    text = "" if value is None else str(value)
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Cf").split())


def sheets(raw):
    """[(name, rows of texts)] of the sheets that can be seen."""
    if raw.startswith(bytes.fromhex("D0CF11E0")):
        raise api.Refused(409, LOCKED if "EncryptedPackage".encode("utf-16-le") in raw else OLD_EXCEL)
    if raw.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):  # a web page that is called .xls
        raise api.Refused(409, OLD_EXCEL)
    from openpyxl import load_workbook  # here, because it is slow to load and rarely needed
    try:
        with closing(load_workbook(BytesIO(raw), read_only=True, data_only=True)) as book:
            found = []
            for sheet in book.worksheets:
                if sheet.sheet_state == "visible":
                    sheet.reset_dimensions()  # some programs write a wrong size
                    rows = sheet.iter_rows(max_row=MOST_ROWS, max_col=MOST_COLUMNS, values_only=True)
                    found.append((sheet.title, [[_text(value) for value in row] for row in rows]))
            return found
    except Exception as error:  # a damaged file fails in many ways
        raise api.Refused(409, NOT_EXCEL) from error


def _is_name(text, find):
    return bool(re.fullmatch(r"(?:[^\W\d_]| ){2,}", plain(text))
                and not re.search(NOT_A_NAME, plain(text)) and find(text) is None)


def _title_columns(row):
    """The columns of names that this row of titles gives, else []."""
    cells = [(i, plain(text)) for i, text in enumerate(row) if text and len(text) < 40]
    both = [i for i, text in cells if re.search(LAST, text) and re.search(FIRST, text)]
    last = [i for i, text in cells if re.search(LAST, text)]
    first = [i for i, text in cells if re.search(FIRST, text)]
    person = [i for i, text in cells if re.search(PERSON, text)]
    return both[:1] or sorted(last[:1] + first[:1]) or person[:1]


def guess(rows, find):
    """(how many names, number of the row of titles or None, columns of the names, column of the types or None)"""
    width = max(map(len, rows), default=0)

    def names(column, start=0):
        return {row[column] for row in rows[start:] if column < len(row) and _is_name(row[column], find)}

    titles = [(i, columns) for i, row in enumerate(rows) if (columns := _title_columns(row))]
    ends = [i for i, _ in titles[1:]] + [len(rows)]
    header, columns, best = None, [], 0
    for (i, some), end in zip(titles, ends):
        n = sum(_is_name(row[some[0]], find) for row in rows[i + 1:end] if some[0] < len(row))
        if n > best:
            header, columns, best = i, some, n
    start = 0 if header is None else header + 1
    title = rows[header] if columns else []
    if not columns and width:
        columns = [max(range(width), key=lambda c: len(names(c)))]
    if len(columns) == 1:  # the other half of the name may be in the next column, without a title of its own
        mine = names(columns[0], start)
        if sum(" " in name for name in mine) < len(mine) / 2:
            near = [c for c in (columns[0] + 1, columns[0] - 1) if 0 <= c < width
                    and not (c < len(title) and title[c]) and len(names(c, start)) > len(mine) / 2]
            columns = sorted(columns + near[:1])

    def fits(column):
        cells = [row[column] for row in rows[start:] if column < len(row) and row[column]]
        titled = column < len(title) and re.search(KIND, plain(title[column]))
        return sum(find(text) is not None for text in cells) + (len(cells) / 2 if titled else 0)

    others = [c for c in range(width) if c not in columns]
    kind = max(others, key=fits, default=None)
    if kind is not None and not fits(kind):
        kind = None
    return len(names(columns[0], start)) if columns else 0, header, columns, kind


def people(rows, header, columns, kind, find):
    """[(name, type as in the file)]"""
    found = []
    started = header is not None or kind is None
    for row in rows[0 if header is None else header + 1:]:
        cell = lambda c: row[c] if c is not None and c < len(row) else ""
        name, text = " ".join(filter(None, map(cell, columns))), cell(kind)
        started = started or find(text) is not None  # above the first type is the title of the page
        if not started or not re.search(r"[^\W\d_]", name) or name.startswith(EXAMPLE.strip()):
            continue
        if not text and re.search(NOT_A_NAME, plain(name)) or _title_columns(row):
            continue
        found.append((name, text))
    return found
