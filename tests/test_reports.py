from io import BytesIO
import unittest

from docx import Document
from openpyxl import load_workbook

from elibrary.reports import make_docx, make_xlsx


class ReportsTests(unittest.TestCase):
    def setUp(self):
        self.run = {
            "author_id": "12345", "author_name": "Иванов Иван Иванович",
            "start_year": 2022, "end_year": 2026,
            "created_at": "2026-10-27T10:00:00", "source_mode": "demo",
            "source_complete": False, "warnings": ["Карточка 4 недоступна"],
        }
        self.results = []
        for number, (status, score, category) in enumerate([
            ("confirmed", 100, "Явное совпадение"),
            ("review", 75, "Вероятное совпадение"),
            ("not_found", 0, "Отсутствие совпадения"),
            ("insufficient", None, "Оценка не рассчитана"),
        ], start=1):
            self.results.append({
                "id": str(number), "title": f"Статья {number}", "year": 2024,
                "url": f"https://elibrary.ru/item.asp?id={number}",
                "authors": ["Иванов И. И.", "Петров П. П."], "journal": "Научный журнал",
                "affiliation": "Полный исходный текст аффилиации Пермский государственный университет",
                "status": status, "score": score, "category": category,
                "explanation": f"Пояснение {number}", "author_verified": number != 4,
            })

    def test_xlsx_includes_every_record_unknown_scores_and_exact_counts(self):
        workbook = load_workbook(BytesIO(make_xlsx(self.run, self.results)))
        self.assertEqual(workbook.sheetnames, ["Результаты", "Ручная проверка", "Параметры и ошибки"])
        sheet = workbook["Результаты"]
        self.assertEqual(sheet.max_row, 5)
        self.assertEqual([sheet.cell(row, 9).value for row in range(2, 6)], [100, 75, 0, "—"])
        self.assertEqual([sheet.cell(row, 10).value for row in range(2, 6)], [r["category"] for r in self.results])
        self.assertEqual(sheet.freeze_panes, "A2")
        self.assertEqual(sheet.auto_filter.ref, "A1:M5")
        self.assertEqual(sheet["M1"].value, "Тип публикации")
        manual = workbook["Ручная проверка"]
        self.assertEqual([manual.cell(row, 4).value for row in range(2, 4)], ["2", "4"])
        values = dict(workbook["Параметры и ошибки"].iter_rows(min_row=2, values_only=True))
        self.assertEqual(values["Всего записей в отчёте"], 4)
        for key in ["Подтверждено", "Ручная проверка", "ПГНИУ не выявлен", "Недостаточно данных"]:
            self.assertEqual(values[key], 1)
        self.assertIn("Неполный", values["Полнота сбора"])
        self.assertIn("Демонстрационные", values["Ограничение режима"])

    def test_spreadsheet_untrusted_formulas_remain_text(self):
        hostile = '=HYPERLINK("https://example.com","click")'
        self.run["author_name"] = hostile
        self.run["warnings"] = [hostile]
        self.results[1]["title"] = hostile
        self.results[1]["affiliation"] = hostile
        self.results[1]["explanation"] = hostile
        workbook = load_workbook(BytesIO(make_xlsx(self.run, self.results)))
        for sheet in workbook:
            for row in sheet:
                for cell in row:
                    self.assertNotEqual(cell.data_type, "f")
        self.assertEqual(workbook["Результаты"]["C3"].value, hostile)
        self.assertEqual(workbook["Результаты"]["C3"].data_type, "s")

    def test_docx_preserves_full_content_categories_unknowns_and_partial_mode(self):
        document = Document(BytesIO(make_docx(self.run, self.results)))
        text = "\n".join(p.text for p in document.paragraphs)
        self.assertIn("Автор: Иванов Иван Иванович", text)
        self.assertIn("AuthorID: 12345", text)
        self.assertIn("Период: 2022–2026", text)
        self.assertIn("Всего записей в отчёте: 4", text)
        self.assertIn("Неполный сбор", text)
        self.assertIn("Демонстрационные данные", text)
        self.assertIn("Оценка уверенности: —", text)
        self.assertIn("Оценка уверенности: 0 %", text)
        for result in self.results:
            for field in ["title", "url", "affiliation", "explanation", "category"]:
                self.assertIn(result[field], text)
        for name in ["Title", "Heading 1", "Heading 2"]:
            self.assertEqual(str(document.styles[name].font.color.rgb), "000000")

    def test_missing_card_is_retained_and_no_data_does_not_become_zero(self):
        missing = {"id": "404", "status": "insufficient", "score": 0, "explanation": "Карточка недоступна"}
        workbook = load_workbook(BytesIO(make_xlsx(self.run, [missing])))
        self.assertEqual(workbook["Результаты"]["D2"].value, "404")
        self.assertEqual(workbook["Результаты"]["I2"].value, "—")
        self.assertEqual(workbook["Ручная проверка"].max_row, 2)
        document = Document(BytesIO(make_docx(self.run, [missing])))
        text = "\n".join(p.text for p in document.paragraphs)
        self.assertIn("ID eLibrary: 404", text)
        self.assertIn("Оценка уверенности: —", text)
        self.assertNotIn("Оценка уверенности: 0 %", text)

    def test_empty_run_has_openable_reports_and_zero_summary(self):
        workbook = load_workbook(BytesIO(make_xlsx(self.run, [])))
        self.assertEqual(workbook["Результаты"].max_row, 1)
        values = dict(workbook["Параметры и ошибки"].iter_rows(min_row=2, values_only=True))
        self.assertEqual(values["Всего записей в отчёте"], 0)
        document = Document(BytesIO(make_docx(self.run, [])))
        self.assertTrue(any("не подтверждает отсутствие публикаций" in p.text for p in document.paragraphs))


if __name__ == "__main__":
    unittest.main()
