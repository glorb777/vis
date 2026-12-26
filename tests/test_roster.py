from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook

from elibrary.roster import load_roster


def workbook_bytes(sheets):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets:
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


class RosterTests(unittest.TestCase):
    def test_real_header_numeric_ids_nbsp_and_missing_ids(self):
        content = workbook_bytes([("Лист1", [
            ["№", "Фамилия, имя, отчество ", "SPIN-код", "AuthorID"],
            [1, " Иванов\u00a0Иван   Иванович ", "1234-5678", "\u00a0147923"],
            [2, "Петров Пётр Петрович", "4321-5678", 77595.0],
            [3, "Нет идентификатора", "9999-9999", "-"],
        ])])
        self.assertEqual(load_roster(content), [
            {"name": "Иванов Иван Иванович", "author_id": "147923", "department": ""},
            {"name": "Петров Пётр Петрович", "author_id": "77595", "department": ""},
        ])

    def test_multisheet_separate_name_columns_profile_link_and_deduplication(self):
        content = workbook_bytes([
            ("Примечания", [["Не таблица сотрудников"]]),
            ("ИСММЭ", [["Список"], ["Фамилия", "Имя", "Отчество", "ID автора"], ["Иванов", "Иван", "Иванович", "00123"]]),
            ("Другие", [["ФИО", "Ссылка на профиль", "Кафедра"],
                        ["Петров Пётр Петрович", "https://elibrary.ru/author_profile.asp?authorid=456", "Экономика"],
                        ["Иванов Иван Иванович", "AuthorID: 123", ""]]),
        ])
        self.assertEqual(load_roster(content), [
            {"name": "Иванов Иван Иванович", "author_id": "123", "department": "ИСММЭ"},
            {"name": "Петров Пётр Петрович", "author_id": "456", "department": "Экономика"},
        ])

    def test_formulas_invalid_ids_and_untrusted_url_are_not_names_or_ids(self):
        content = workbook_bytes([("Лист1", [
            ["ФИО", "AuthorID"], ["Иванов Иван", "=100+23"],
            ['=HYPERLINK("https://example.com","Иванов")', 123],
            ["Иванов Иван", "https://example.com/?authorid=123"],
            ["Иванов Иван", "1234-5678"], ["Иванов Иван", 0],
            ["Иванов Иван", 12.5], ["Иванов Иван", True],
            ["Иванов Иван", "неизвестно"], ["Иванов Иван", 123],
        ])])
        self.assertEqual(load_roster(content), [{"name": "Иванов Иван", "author_id": "123", "department": ""}])

    def test_conflicting_names_for_same_id_require_correction(self):
        content = workbook_bytes([("Лист1", [["ФИО", "AuthorID"], ["Иванов Иван", 123], ["Петров Пётр", 123]])])
        with self.assertRaisesRegex(ValueError, "разные ФИО"):
            load_roster(content)

    def test_path_import_preserves_original_bytes(self):
        content = workbook_bytes([("Лист1", [["ФИО", "AuthorID"], ["Иванов Иван", 123]])])
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            path = Path(folder) / "staff.xlsx"
            path.write_bytes(content)
            self.assertEqual(load_roster(path)[0]["author_id"], "123")
            self.assertEqual(path.read_bytes(), content)

    def test_unrecognized_headers_raise_instead_of_silent_empty_roster(self):
        content = workbook_bytes([("Лист1", [["ФИО", "SPIN-код"], ["Иванов Иван", "1234-5678"]])])
        with self.assertRaisesRegex(ValueError, "AuthorID"):
            load_roster(content)
