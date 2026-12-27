import json
from io import BytesIO

from ecole import api, assign, excel, sheets, solve
from ecole.teachers_file import _openpyxl
from tests.test_check import Tiny
from tests.test_db import Case
from tests.test_server import Web

openpyxl = _openpyxl()


def opened(raw):
    return openpyxl.load_workbook(BytesIO(raw))


def texts(page):
    return [cell.value for row in page.iter_rows() for cell in row if cell.value is not None]


class Small(Tiny, Web):
    def setUp(self):
        super().setUp()
        self.by_hand()

    def excel(self, name, chosen):
        answer, raw = self.raw("POST", "/api/excel", json.dumps({"list": name, "sheets": chosen}),
                               {"Content-Type": "application/json"})
        self.assertEqual(answer.status, 200, raw[:200])
        return opened(raw)

    def test_every_list(self):
        for name, heads in self.call("GET", "sheets")[1]["lists"].items():
            if name == "rooms":
                continue
            count = sum(len(head["items"]) for head in heads)
            book = self.excel(name, list(range(count)))
            self.assertEqual(len(book.worksheets), count)
            for page in book.worksheets:
                self.assertTrue(page.sheet_view.rightToLeft)
                self.assertEqual((page.page_setup.orientation, page.page_setup.paperSize,
                                  page.sheet_properties.pageSetUpPr.fitToPage), ("landscape", 9, True))

    def test_tabs(self):
        used = set()
        found = [excel._tab(name, used) for name in ["a/b:c*?[d]\\", "x" * 40, "X" * 40, "'", "'"]]
        self.assertEqual(found, ["a b c d", "x" * 31, "X" * 29 + " 2", "ورقة", "ورقة 2"])

    def test_a_name_is_never_a_formula(self):
        self.change("UPDATE teachers SET name = '=1+1' WHERE id = 30")
        cells = [c for page in self.excel("office", [1]).worksheets for row in page.iter_rows() for c in row]
        self.assertEqual([c.data_type for c in cells if c.value == "=1+1"], ["s"])

    def test_refused(self):
        for body in ({}, {"list": "rooms", "sheets": [0]}, {"list": "groups", "sheets": []},
                     {"list": "groups", "sheets": [99]}, {"list": "groups", "sheets": ["0"]}):
            self.assertEqual(self.call("POST", "excel", body), (400, {"error": api.INCOMPLETE}))


class RealSchool(Case):
    def test_all_sessions(self):
        """The file of all groups and of all teachers has every session, in its day, as long as it is."""
        class Enough(Exception):
            pass

        def first(phase, best, sessions=None, empty=None):
            if sessions:
                raise Enough(sessions)

        assign.assign(self.db, save=True)
        data = solve.read(self.db)
        with self.assertRaises(Enough) as made:
            solve.Run(data, threads=2, report=first).timetable()
        solve.save(self.db, data, made.exception.args[0])
        answer = sheets.answer()

        for name in ("groups", "teachers"):
            found = [item for head in answer["lists"][name] for item in head["items"]]
            book = opened(excel.answer({"list": name, "sheets": list(range(len(found)))}))
            self.assertEqual(len(book.sheetnames), len(found))
            self.assertEqual(len({title.lower() for title in book.sheetnames}), len(found))
            self.assertLessEqual(max(map(len, book.sheetnames)), 31)
            for item, page in zip(found, book.worksheets):
                sheet = item["sheet"]
                rows = {row[0].value.split("\n")[0]: [c.value for c in row[1:] if c.value]
                        for row in page.iter_rows() if isinstance(row[0].value, str)}
                for day in sheet["days"]:
                    if "axis" in sheet:
                        expected = ["\n".join([c["time"], *filter(None, c["texts"])]) for c in day["cells"]]
                        if day["free"]:
                            expected = [answer["school"]["word_free_day"]]
                    else:
                        expected = [f"{p['name']}\n{p['length']}" for p in day["pieces"] if p["type"] == "session"]
                    got = [v for v in rows[day["name"]] if v != answer["school"]["word_break"]]
                    self.assertEqual(got, expected, (page.title, day["name"]))
                if "usual" in sheet:
                    for period in sheet["usual"]:
                        self.assertTrue(any(period["text"] in str(v) for v in texts(page)), page.title)
