import json
from io import BytesIO
from unittest import mock

from openpyxl import Workbook, load_workbook

from ecole import api, teachers_file
from tests.test_db import Case
from tests.test_server import Web

# Invented names.
PEOPLE = [("بن سالم أمينة", 1), ("قاسمي يوسف", 2), ("مرابط ليلى", 3), ("زروقي كريم", 4)]
NAMES = {1: "اللغة العربية", 2: "التربية البدنية", 3: "اللغة الفرنسية", 4: "اللغة الإنجليزية"}


def excel(rows, merged=()):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    for area in merged:
        book.active.merge_cells(area)
    file = BytesIO()
    book.save(file)
    return file.getvalue()


class Read(Case):
    def read(self, rows, merged=()):
        """[(name, id of the type)] as the program finds them by itself."""
        find = teachers_file._kind_finder(self.db)
        (_, cells), = teachers_file.sheets(excel(rows, merged))
        _, header, columns, kind = teachers_file.guess(cells, find)
        return [(name, find(text)) for name, text in teachers_file.people(cells, header, columns, kind, find)]

    def test_clean(self):
        rows = [(name, NAMES[kind]) for name, kind in PEOPLE]
        self.assertEqual(self.read([("الاسم واللقب", "النوع"), *rows]), PEOPLE)
        self.assertEqual(self.read(rows), PEOPLE)

    def test_title_and_merged_cells_above(self):
        rows = [("مدرسة الأمل",), (), ("قائمة الأساتذة",), ("الرقم", "الاسم واللقب", "المادة")]
        rows += [(i, name, NAMES[kind]) for i, (name, kind) in enumerate(PEOPLE, 1)] + [(None, "توقيع المدير")]
        self.assertEqual(self.read(rows, ["A1:C1", "A3:C3"]), PEOPLE)

    def test_two_name_columns(self):
        rows = [(*name.rsplit(" ", 1), NAMES[kind]) for name, kind in PEOPLE]
        for titles in (("اللقب", "الاسم", "المادة"), ("الاسم واللقب", None, "المادة"), ("Nom", "Prénom", "Matière")):
            self.assertEqual(self.read([titles, *rows]), PEOPLE, titles)

    def test_empty_rows(self):
        rows = [row for name, kind in PEOPLE for row in ((), (name, NAMES[kind]), (None, None))]
        self.assertEqual(self.read([("الاسم", "النوع"), *rows]), PEOPLE)

    def test_no_type_column(self):
        self.assertEqual(self.read([("اللقب والاسم",), *[(name,) for name, _ in PEOPLE]]), [(n, None) for n, _ in PEOPLE])

    def test_types_in_many_ways(self):
        find = teachers_file._kind_finder(self.db)
        for kind, texts in {
            1: ("عربية", "لغة  عربية", "اللغه العربيه", "العَرَبِيَّة", "أستاذة اللغة العربية", "Arabe", "رياضيات"),
            2: ("رياضة", "تربية بدنية", "التربية البدنية و الرياضية", "تربية رياضية", "EPS"),
            3: ("فرنسية", "français", "FRANCAIS", "أستاذ(ة) الفرنسية", "Professeur de français"),
            4: ("انجليزية", "إنجليزيّة", "الإنجليزيه", "anglais"),
            None: ("", "إعلام آلي", "عربية وفرنسية", "أستاذ المدرسة الابتدائية"),
        }.items():
            for text in texts:
                self.assertEqual(find(text), kind, text)

    def test_not_excel(self):
        for raw, sentence in ((b"name;type", teachers_file.WRONG_FILE), (b"PK\3\4 damaged", teachers_file.WRONG_FILE),
                              (bytes.fromhex("D0CF11E0A1B11AE1"), teachers_file.OLD_EXCEL),
                              (b"<html><table>", teachers_file.OLD_EXCEL)):
            with self.assertRaises(api.Refused) as refused:
                teachers_file.sheets(raw)
            self.assertEqual(str(refused.exception), sentence)


class Import(Web):
    def read(self, raw, query=""):
        answer, data = self.raw("POST", "/api/teachers-file/read" + query, raw, {"Content-Type": "application/octet-stream"})
        return answer.status, json.loads(data)

    def test_preview(self):
        self.db.execute("INSERT INTO teachers (name, kind_id) VALUES ('بن سالم امينه', 1)")
        self.db.commit()
        before = list(self.db.iterdump())
        rows = [("الاسم", "النوع"), *[(n, NAMES[k]) for n, k in PEOPLE], (PEOPLE[1][0], "رياضة"), ("عمار نادية", "إعلام آلي")]
        status, page = self.read(excel(rows))
        self.assertEqual(status, 200, page)
        self.assertEqual([(r["state"], r["kind_id"]) for r in page["rows"]],
                         [("exists", 1), ("new", 2), ("new", 3), ("new", 4), ("twice", 2), ("new", None)])
        self.assertEqual((page["names"], page["kind"], len(page["invented"])), ([0], 1, 31))
        self.assertEqual({r["kind_id"] for r in self.read(excel(rows), "?names=0&kind=-1")[1]["rows"]}, {None})
        self.assertEqual(self.read(excel(rows), "?sheet=7")[0], 400)
        self.assertEqual(self.read(excel(rows), "?names=x")[0], 400)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_refused_files(self):
        self.assertEqual(self.read(b"x"), (409, {"error": teachers_file.WRONG_FILE}))
        self.assertEqual(self.read(excel([("الاسم", "النوع")])), (409, {"error": teachers_file.EMPTY}))
        with mock.patch.object(teachers_file, "MAX_FILE", 10):
            self.assertEqual(self.read(b"x" * 11), (413, {"error": teachers_file.TOO_BIG}))
        self.assertEqual(self.raw("POST", "/api/teachers-file/read", b"x", {"Content-Type": "text/plain"})[0].status, 400)

    def test_save_in_the_place_of_the_invented(self):
        links = [tuple(row) for row in self.db.execute("SELECT * FROM links")]
        status, data = self.call("POST", "teachers-file/save", [
            {"name": "بن سالم أمينة", "kind_id": 1, "replaces": 5}, {"name": "قاسمي يوسف", "kind_id": 2, "replaces": None}])
        self.assertEqual((status, data), (200, {"message": teachers_file.SAVED.format(n=2) + teachers_file.LEFT.format(n=30)}))
        self.assertEqual(self.one("SELECT name FROM teachers WHERE id = 5"), "بن سالم أمينة")
        self.assertEqual(self.one("SELECT count(*) FROM teachers"), 32)
        self.assertEqual([tuple(row) for row in self.db.execute("SELECT * FROM links")], links)

    def test_all_or_nothing(self):
        self.db.execute("UPDATE teachers SET name = 'زروقي كريم' WHERE id = 1")  # a real name now
        self.db.commit()
        before = list(self.db.iterdump())
        good = {"name": "بن سالم أمينة", "kind_id": 1, "replaces": 5}
        for bad, status in (({"name": "عمار نادية", "kind_id": 1, "replaces": 1}, 409),  # never a real teacher
                            ({"name": "عمار نادية", "kind_id": 1, "replaces": 5}, 409),  # one place twice
                            ({"name": "عمار نادية", "kind_id": 1, "replaces": 25}, 409),  # another type
                            ({"name": "زُروقي كريم", "kind_id": 1, "replaces": None}, 409),  # exists
                            ({"name": "بن سالم امينة", "kind_id": 1, "replaces": None}, 409),  # twice
                            ({"name": "عمار نادية", "kind_id": 99, "replaces": None}, 409),
                            ({"name": " ", "kind_id": 1, "replaces": None}, 400),
                            ({"name": "عمار نادية", "kind_id": None, "replaces": None}, 400)):
            with self.subTest(bad=bad):
                self.assertEqual(self.call("POST", "teachers-file/save", [good, bad])[0], status)
                self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.call("POST", "teachers-file/save", [])[0], 400)

    def test_model(self):
        answer, raw = self.raw("GET", "/api/teachers-file/model")
        self.assertEqual(answer.status, 200)
        self.assertIn("attachment", answer.headers["Content-Disposition"])
        self.assertEqual(self.read(raw), (409, {"error": teachers_file.EMPTY}))  # the examples are not teachers
        book = load_workbook(BytesIO(raw))
        book.active.append(PEOPLE[0][:1] + ("عربية",))
        file = BytesIO()
        book.save(file)
        self.assertEqual([(r["name"], r["kind_id"]) for r in self.read(file.getvalue())[1]["rows"]], [PEOPLE[0]])
