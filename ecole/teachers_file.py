"""The teachers of an Excel file: find their names and types, and save them, all or none."""
import json
import re
import sys
import unicodedata
from contextlib import closing
from io import BytesIO

from ecole import api, db

MAX_FILE = 5_000_000  # bytes
# shortcut: later rows and columns are not read; raise it if a list of teachers is ever that long.
MOST_ROWS, MOST_COLUMNS = 2000, 40

OLD_EXCEL = "افتح الملف في Excel واحفظه بصيغة xlsx ثم أعد المحاولة."
LOCKED = "هذا الملف محمي بكلمة سر. افتحه في Excel، احذف كلمة السر واحفظه، ثم أعد المحاولة."
WRONG_FILE = "هذا الملف ليس ملف Excel، أو هو تالف. اختر ملفا ينتهي اسمه بـ xlsx."
TOO_BIG = "هذا الملف كبير جدا (أكثر من 5 ميغابايت). احفظ قائمة الأساتذة وحدها في ملف جديد، ثم أعد المحاولة."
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
MODEL_TITLES = ("الاسم واللقب", "النوع")
MODEL_NAME = "نموذج الأساتذة.xlsx"
SAVED = "عدد الأساتذة المحفوظين من الملف: {n}."
LEFT = " بقي في القائمة أساتذة تجريبيون: {n}. احذفهم من صفحة الأساتذة إذا لم تحتج إليهم."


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


def _openpyxl():
    """Loaded only when it is needed, and without numpy: that makes it 3 times slower and larger, for nothing here."""
    is_free = "numpy" not in sys.modules
    if is_free:
        sys.modules["numpy"] = None
    try:
        import openpyxl
        return openpyxl
    finally:
        if is_free:
            del sys.modules["numpy"]


def sheets(raw):
    """[(name, rows of texts)] of the sheets that can be seen."""
    if raw.startswith(bytes.fromhex("D0CF11E0")):
        raise api.Refused(409, LOCKED if "EncryptedPackage".encode("utf-16-le") in raw else OLD_EXCEL)
    if raw.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):  # a web page that is called .xls
        raise api.Refused(409, OLD_EXCEL)
    openpyxl = _openpyxl()
    try:
        with closing(openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=True)) as book:
            found = []
            for sheet in book.worksheets:
                if sheet.sheet_state == "visible":
                    sheet.reset_dimensions()  # some programs write a wrong size
                    rows = sheet.iter_rows(max_row=MOST_ROWS, max_col=MOST_COLUMNS, values_only=True)
                    found.append((sheet.title, [[_text(value) for value in row] for row in rows]))
            return found
    except Exception as error:  # a damaged file fails in many ways
        raise api.Refused(409, WRONG_FILE) from error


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


def _invented(con):
    """The teachers that still have a name of the starting values, those with groups first."""
    names = {t["name"] for t in json.loads((db.HERE / "seed.json").read_text(encoding="utf-8"))["teachers"]}
    found = [t for t in api.LISTS["teachers"](con)["rows"] if t["name"] in names]
    return sorted(found, key=lambda t: not t["groups"])


def preview(raw, choice):
    """What the file would add. choice: what he changed himself: sheet, names (one or two columns), kind (-1: none).

    rows: name, text (the type as in the file), kind_id or None, state: new, exists or twice (in the file)"""
    if any(not re.fullmatch(r"-1|\d{1,3}(,\d{1,3})?", value) for value in choice.values()):
        raise api.Refused(400, api.INCOMPLETE)
    pages = sheets(raw)
    with closing(db.connect()) as con:
        find = _kind_finder(con)
        guesses = [guess(rows, find) for _, rows in pages]
        counts = [len(people(rows, *g[1:], find)) for (_, rows), g in zip(pages, guesses)]
        if not any(counts):
            raise api.Refused(409, EMPTY)
        numbers = {key: [int(n) for n in value.split(",")] for key, value in choice.items()}
        sheet = numbers.get("sheet", [max(range(len(pages)), key=lambda i: (min(counts[i], guesses[i][0]), counts[i]))])[0]
        if sheet not in range(len(pages)):
            raise api.Refused(400, api.INCOMPLETE)
        rows = pages[sheet][1]
        _, header, columns, kind = guesses[sheet]
        columns = numbers.get("names", columns)
        kind = numbers.get("kind", [-1 if kind is None else kind])[0]
        existing = {name_key(t["name"]) for t in con.execute("SELECT name FROM teachers")}
        found, seen = [], set()
        for name, text in people(rows, header, columns, None if kind < 0 else kind, find):
            key = name_key(name)
            state = "exists" if key in existing else "twice" if key in seen else "new"
            seen.add(key)
            found.append({"name": name, "text": text, "kind_id": find(text), "state": state})
        titles = []
        for c in range(max(map(len, rows), default=0)):
            cells = [row[c] for row in rows[header or 0:] if c < len(row) and row[c]]
            if cells:
                titles.append({"id": c, "name": cells[0][:40]})
        return {"sheets": [name for name, _ in pages], "sheet": sheet, "columns": titles, "names": columns, "kind": kind,
                "rows": found, "kinds": [dict(k) for k in con.execute("SELECT id, name FROM kinds ORDER BY id")],
                "invented": [{key: t[key] for key in ("id", "name", "kind_id", "groups")} for t in _invented(con)]}


def save(body):
    """Add the teachers [{name, kind_id, replaces}], all or none. replaces: the id of an invented teacher or None."""
    with closing(db.connect()) as con:
        return api.run(_save, con, body, True)


def _save(con, body, sure):
    if not isinstance(body, list) or not body or not all(
            isinstance(t, dict) and t.keys() == {"name", "kind_id", "replaces"} and isinstance(t["name"], str)
            and type(t["kind_id"]) is int and (t["replaces"] is None or type(t["replaces"]) is int) for t in body):
        raise api.Refused(400, api.INCOMPLETE)
    invented = {t["id"]: t["kind_id"] for t in _invented(con)}
    existing = {name_key(t["name"]) for t in con.execute("SELECT name FROM teachers")}
    for t in body:
        name, key = _text(t["name"]), name_key(t["name"])
        if not key:
            raise api.Refused(400, api.INCOMPLETE)
        if key in existing or t["replaces"] is not None and invented.pop(t["replaces"], None) != t["kind_id"]:
            raise api.Refused(409, CHANGED)
        existing.add(key)
        if t["replaces"] is None:
            con.execute("INSERT INTO teachers (name, kind_id) VALUES (?, ?)", [name, t["kind_id"]])
        else:
            con.execute("UPDATE teachers SET name = ? WHERE id = ?", [name, t["replaces"]])
    db.copy("import")  # reads the disk, where nothing has changed yet
    return {"message": SAVED.format(n=len(body)) + LEFT.format(n=len(invented)) * bool(invented)}


def model():
    """An empty file to fill: the two columns, and one example per type, which people() leaves out."""
    openpyxl = _openpyxl()
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "الأساتذة"
    sheet.sheet_view.rightToLeft = True
    sheet.append(MODEL_TITLES)
    with closing(db.connect()) as con:
        for i, kind in enumerate(con.execute("SELECT name FROM kinds ORDER BY id"), 1):
            sheet.append((f"{EXAMPLE}الاسم واللقب {i}", kind["name"]))
    for cell in sheet[1]:
        cell.font = openpyxl.styles.Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = 36
    file = BytesIO()
    book.save(file)
    return file.getvalue()
