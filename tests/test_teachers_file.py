from io import BytesIO

from openpyxl import Workbook

from ecole import api, teachers_file
from tests.test_db import Case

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
        for raw, sentence in ((b"name;type", teachers_file.NOT_EXCEL), (b"PK\3\4 damaged", teachers_file.NOT_EXCEL),
                              (bytes.fromhex("D0CF11E0A1B11AE1"), teachers_file.OLD_EXCEL),
                              (b"<html><table>", teachers_file.OLD_EXCEL)):
            with self.assertRaises(api.Refused) as refused:
                teachers_file.sheets(raw)
            self.assertEqual(str(refused.exception), sentence)
