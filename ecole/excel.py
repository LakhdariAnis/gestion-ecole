"""حفظ Excel: the chosen sheets of عرض وطباعة as one workbook, to read and print.

Nothing is computed here: the sheets are those of ecole/sheets.py, placed as ecole/web/sheets.js places them.
A sheet is a list of lines of cells. A cell has its place from the right edge in mm, as on the page; the columns of
Excel are the edges of all cells, and a cell that covers several columns is merged.
"""
import re
from bisect import bisect_left
from collections import defaultdict
from io import BytesIO

from ecole import api, sheets, wording
from ecole.teachers_file import _openpyxl

WIDTH, HEIGHT, DAY, GAP = 281, 547, 20, 4  # mm, points, mm, mm: an A4 page without its margins
TAB = 31
LISTS = ("groups", "teachers", "office")


def answer(body):
    """The bytes of the file. body: {list, sheets: [place in the list, as in the box of the page]}."""
    name, chosen = (body.get("list"), body.get("sheets")) if isinstance(body, dict) else (None, None)
    data = sheets.answer()
    found = [(head["name"], item) for head in data["lists"][name] for item in head["items"]] if name in LISTS else []
    if not isinstance(chosen, list) or not chosen or not all(type(at) is int and 0 <= at < len(found) for at in chosen):
        raise api.Refused(400, api.INCOMPLETE)
    openpyxl = _openpyxl()
    book = openpyxl.Workbook()
    book.remove(book.active)
    used = set()
    for at in chosen:
        head, item = found[at]
        sheet, school = item["sheet"], defaultdict(str, data["school"])  # a row that is not there is empty
        if name == "office":
            lines = _staff(school, sheet) if "teachers" in sheet else _general(school, sheet)
        else:
            lines = _clock(school, sheet) if "axis" in sheet else _group(school, sheet)
        title = f"{head} {item['name']}" if name == "groups" else item["name"]
        _draw(openpyxl, book.create_sheet(_tab(title, used)), lines)
    file = BytesIO()
    book.save(file)
    return file.getvalue()


def _tab(name, used):
    """At most 31 letters, without the signs that Excel forbids, never twice the same: capitals do not count."""
    name = " ".join(re.sub(r"[\[\]:*?/\\\x00-\x1f]", " ", name).split()).strip("' ") or "ورقة"
    made, n = name[:TAB].rstrip("' "), 1
    while made.lower() in used:
        n += 1
        made = f"{name[:TAB - len(str(n)) - 1].rstrip()} {n}"
    used.add(made.lower())
    return made


def _cell(start, end, text="", size=11, bold=False, color=None, border=True, turned=False, align="center"):
    return start, end, text, (size, bold, color, border, turned, align)


def _light(color):
    """As light() in sheets.js."""
    return "#" + "".join(f"{int(255 - (255 - int(color[i:i + 2], 16)) * 0.6 + 0.5):02x}" for i in (1, 3, 5))


def _even(start, end, texts, **style):
    """Cells of one width, side by side."""
    wide = (end - start) / len(texts)
    return [_cell(start + i * wide, start + (i + 1) * wide, text, **style) for i, text in enumerate(texts)]


def _head(school, title, under, facts):
    """As head() in app.js: the school on the right, the title in the middle, whose sheet on the left."""
    right = [f"{school[word]}: {school[key]}" for word, key in
             (("word_directorate", "directorate"), ("word_district", "district"), ("word_school", "name"))]
    middle = [school["header_1"], school["header_2"], title, under]
    left = [f"{key}: {value}" for key, value in [(school["word_year"], school["year"]), *facts]]
    lines = []
    for i, text in enumerate(middle):
        line = [_cell(72, WIDTH - 72, text, size=16 if i == 2 else 11, bold=i >= 2, border=False)]
        for at, column in ((0, right), (WIDTH - 72, left)):
            line.append(_cell(at, at + 72, column[i] if i < len(column) else "", border=False, align="right"))
        lines.append((24 if i == 2 else 17, line))
    return [*lines, (6, [])]


def _signatures(school):
    texts = [school[key] for key in ("sign_teacher", "sign_director", "sign_inspector")]
    texts[1] += f"\n{school['director']}"
    return [(6, []), (48, _even(0, WIDTH, texts, bold=True, border=False))]


def _left(lines):
    """The height that is left for the days."""
    return HEIGHT - sum(height for height, _ in lines)


def _group(school, sheet):
    word = wording.of_name
    facts = [(school["word_level"], sheet["level"]), (school["word_teacher"], sheet["teacher"])]
    own = "own" in sheet
    if own:
        facts.append((f"{school['word_hours']} {word(school['word_teacher'])}", sheet["own"]))
    lines = _head(school, f"{school['word_timetable']} {sheet['title']}", sheet["shift"], facts)

    table = [*sheet["table"], {"name": school["word_total"], **sheet["total"]}]
    for title, key in (("word_subject", "name"), ("word_count", "count"), ("word_hours", "hours")):
        cells = [_cell(0, 30, school[title], size=10, bold=True)]
        wide = (WIDTH - 30) / len(table)
        for i, subject in enumerate(table):
            color = None
            if own:
                color = "#cccccc" if subject.get("other") else None
            elif key == "name" and subject.get("color"):
                color = _light(subject["color"])
            cells.append(_cell(30 + i * wide, 30 + (i + 1) * wide, subject[key], size=10,
                               bold=key == "name" or i == len(table) - 1, color=color))
        lines.append((26 if key == "name" else 15, cells))  # a long name takes two lines
    lines.append((6, []))

    names = [school["word_morning"], school["word_afternoon"]]
    titles, x = [_cell(0, DAY, school["word_day"], bold=True, color="#eeeeee")], DAY
    scale = (WIDTH - DAY - sheet["gaps"] * GAP) / max(sheet["width"], 1)
    for i, period in enumerate(sheet["usual"]):
        if i:
            titles.append(_cell(x, x + GAP, color="#777777"))
            x += GAP
        text = f"{names[i]} {period['text']}" if len(sheet["usual"]) == len(names) else period["text"]
        titles.append(_cell(x, x + period["minutes"] * scale, text, color="#eeeeee"))
        x += period["minutes"] * scale
    lines.append((22, titles))

    under = _signatures(school)
    if own:
        under.insert(0, (15, [_cell(0, WIDTH, school["word_others"], size=10, border=False, align="right")]))
    height = (_left(lines) - sum(h for h, _ in under)) / max(len(sheet["days"]), 1)
    for day in sheet["days"]:
        name = f"{day['name']}\n{day['band']}" if day["band"] else day["name"]
        cells, x = [_cell(0, DAY, name, size=8 if day["band"] else 11, bold=True, color="#eeeeee")], DAY
        gaps = [p for p in day["pieces"] if p["type"] == "gap"]
        # A full day with fewer gaps than the others is stretched to the end of its line, as on the page.
        full = sum(p["minutes"] for p in day["pieces"] if p["type"] != "gap") == sheet["width"]
        day_scale = (WIDTH - DAY - len(gaps) * GAP) / sheet["width"] if full else scale
        for piece in day["pieces"]:
            type = piece["type"]
            end = x + (GAP if type == "gap" else piece["minutes"] * day_scale)
            if type == "session":
                color = _light(piece["color"])
                if own:
                    color = "#cccccc" if piece["other"] else None
                cells.append(_cell(x, end, f"{piece['name']}\n{piece['length']}", bold=True, color=color))
            elif type == "break":
                cells.append(_cell(x, end, school["word_break"], size=9, turned=True))
            else:
                cells.append(_cell(x, end, color="#777777" if type == "gap" else None))
            x = end
        lines.append((height, cells))
    return lines + under


def _clock(school, sheet):
    """A shared teacher: every session at its time, what is empty is free."""
    lines = _head(school, f"{school['word_timetable']} {wording.of_name(school['word_teacher'])}", sheet["name"],
                  [("النوع", sheet["kind"]), (school["word_hours"], sheet["hours"])])
    start, end = sheet["axis"]

    def at(minutes):
        return DAY + (minutes - start) / (end - start) * (WIDTH - DAY)

    hours = sheet["hours_shown"]
    lines.append((22, [_cell(0, DAY, school["word_day"], bold=True, color="#eeeeee")] + [
        _cell(at(hour["start"]), at(hour["start"] + 60), hour["text"], color="#eeeeee", align="right")
        for hour in hours[:-1]]))
    under = _signatures(school)
    height = (_left(lines) - sum(h for h, _ in under)) / max(len(sheet["days"]), 1)
    for day in sheet["days"]:
        cells = [_cell(0, DAY, day["name"], bold=True, color="#eeeeee")]
        found = []  # [start, end, texts, colour]: two sessions at one time share a cell, Excel allows no overlap
        for c in day["cells"]:
            text = "\n".join([c["time"], *filter(None, c["texts"])])
            if found and c["start"] < found[-1][1]:
                found[-1][1] = max(found[-1][1], c["start"] + c["minutes"])
                found[-1][2] += "\n" + text
            else:
                found.append([c["start"], c["start"] + c["minutes"], text, _light(c["color"])])
        x = DAY
        for first, last, text, color in found:
            if at(first) > x:
                cells.append(_cell(x, at(first)))
            cells.append(_cell(at(first), at(last), text, size=10, bold=True, color=color))
            x = at(last)
        if day["free"] and not found:
            cells.append(_cell(DAY, WIDTH, school["word_free_day"], size=14, bold=True))
        elif x < WIDTH:
            cells.append(_cell(x, WIDTH))
        lines.append((height, cells))
    return lines + under


def _office_head(school, title):
    return [(26, [_cell(0, 90, school["name"], border=False, align="right"),
                  _cell(90, WIDTH - 90, title, size=16, bold=True, border=False),
                  _cell(WIDTH - 90, WIDTH, f"{school['word_year']}: {school['year']}", border=False)]), (6, [])]


def _general(school, sheet):
    days = sheet["days"]
    lines = _office_head(school, sheet["name"])
    lines.append((20, [_cell(0, 24, "الفوج", bold=True, color="#eeeeee"),
                       *_even(24, WIDTH, days, bold=True, color="#eeeeee")]))
    height = _left(lines) / max(len(sheet["groups"]), 1)
    wide = (WIDTH - 24) / max(len(days), 1)
    for group in sheet["groups"]:
        cells = [_cell(0, 24, group["title"], size=9, bold=True, color="#eeeeee")]
        for i, found in enumerate(group["days"]):
            start = 24 + i * wide
            if not found:
                cells.append(_cell(start, start + wide))
                continue
            size = 8 if len(found) == 1 else 6
            for n, s in enumerate(found):
                cells.append(_cell(start + n * wide / len(found), start + (n + 1) * wide / len(found),
                                   # one line less when the session is alone, so that a row of 20 groups is high enough
                                   f"{s['name']}{' ' if len(found) == 1 else chr(10)}{s['time']}\n{s['teacher']}",
                                   size=size, color=_light(s["color"])))
        lines.append((height, cells))
    return lines


def _staff(school, sheet):
    lines = _office_head(school, sheet["name"])
    edges = (0, 70, 110, 240, WIDTH)

    def line(texts, **style):
        return [_cell(start, end, text, align="right", **style) for start, end, text in zip(edges, edges[1:], texts)]

    lines.append((18, line(["الأستاذ", "النوع", "الأفواج", "الحجم الساعي"], bold=True, color="#eeeeee")))
    height = min(18, _left(lines) / max(len(sheet["teachers"]), 1))
    for t in sheet["teachers"]:
        lines.append((height, line([t["name"], t["kind"], t["groups"], t["hours"]], size=10)))
    return lines


def _draw(openpyxl, page, lines):
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    # The columns: every edge of a cell. Edges closer than 1 mm are one, else there are columns of no width.
    edges = [0]
    for x in sorted({x for _, cells in lines for cell in cells for x in cell[:2]}):
        if x - edges[-1] > 1:
            edges.append(x)

    def column(x):
        i = bisect_left(edges, x)
        return min((j for j in (i - 1, i) if 0 <= j < len(edges)), key=lambda j: abs(edges[j] - x))

    page.sheet_view.rightToLeft = True
    page.sheet_view.showGridLines = False
    for i, (start, end) in enumerate(zip(edges, edges[1:]), 1):
        page.column_dimensions[get_column_letter(i)].width = (end - start) * 0.54  # mm to letters
    styles = {}
    thin = Side(style="thin")
    for row, (height, cells) in enumerate(lines, 1):
        page.row_dimensions[row].height = height
        for start, end, text, style in cells:
            first, last = column(start) + 1, column(end)
            if last < first:
                continue
            if style not in styles:
                size, bold, color, border, turned, align = style
                styles[style] = (
                    Font(name="Arial", size=size, bold=bold),
                    PatternFill("solid", fgColor=color[1:]) if color else PatternFill(),
                    Border(left=thin, right=thin, top=thin, bottom=thin) if border else Border(),
                    Alignment(horizontal=align, vertical="center", wrap_text=True, readingOrder=2,
                              textRotation=90 if turned else 0))
            cell = page.cell(row, first, ILLEGAL_CHARACTERS_RE.sub("", str(text)) if text != "" else None)
            if cell.value is not None:
                cell.data_type = "s"  # a name that starts with = is not a formula
            cell.font, cell.fill, cell.border, cell.alignment = styles[style]
            if last > first:
                page.merge_cells(start_row=row, end_row=row, start_column=first, end_column=last)

    page.page_setup.paperSize = page.PAPERSIZE_A4
    page.page_setup.orientation = "landscape"
    page.sheet_properties.pageSetUpPr.fitToPage = True  # fitToWidth and fitToHeight are 1 by default
    page.print_options.horizontalCentered = True
    margins = page.page_margins
    margins.left = margins.right = margins.top = margins.bottom = 8 / 25.4
    margins.header = margins.footer = 0
