from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from docx import Document
from openpyxl import Workbook
from unittest.mock import patch

from elibrary.models import UmrWorkspace, NirEntry
from elibrary.umr import blocks
from elibrary.umr_data import DEPT, parse_helios, science, dates, supplement
from django.contrib.auth import get_user_model


def book(*rows, title="за 2026"):
    w = Workbook()
    sheet = w.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    f = BytesIO()
    w.save(f)
    return SimpleUploadedFile("отчет.xlsx", f.getvalue())


def sample():
    return book(["Подготовка учебно-методических пособий, учебников"],
        ["№", "Автор(ы)", "Название", "Срок исполнения"],
        [1, "Автор", "Книга", 2026],
        [2, "Иванов В.В.", "Рукопись", "март 2026", "", "", "пока не издано"],
        ["Статьи в БЕЛОМ СПИСКЕ"], [1,"А","Другая статья",2026],
        ["Статьи студентов или со студентами"], [1,"Б","Статья студента","февраль 2026"],
        ["Участие в конференциях"],
        [1,"В","Доклад", "Пермь", "18 марта – 29 апреля 2026 г."],
        [2,"В","Другой доклад", "Пермь", "21–24.09.2026"],
        ["", "", "Программы для ЭВМ"], [3,"Г","Регистрация","2026"],
        ["Проведение конференций"], ["методические семинары (за исключением кафедральных)"])


def test_dates():
    for text, start, end in [
        ("18 марта – 29 апреля 2026 г.", "2026-03-18", "2026-04-29"),
        ("21–24.09.2026", "2026-09-21", "2026-09-24"),
        ("Январь 2026 (опубликовано) Май 2025", "2026-01-01", "2026-01-31"),
        ("25.04.2025-26.04.2025", "2025-04-25", "2025-04-26"),
        ("22-23 апреля 2026 г.", "2026-04-22", "2026-04-23")]:
        a, b, _ = dates(text, 2025)
        assert (str(a),str(b)) == (start,end)


def test_psu_rowspan():
    rows = parse_helios(f"""<h2>{DEPT}</h2><table>
        <tr><td rowspan="2">Иванов Пётр</td><td rowspan="2">доцент</td>
        <td>2025</td><td>72</td><td>ИКТ</td></tr>
        <tr><td>2026</td><td>24</td><td>стажировка на предприятии</td></tr></table>""")
    assert rows[0]["code"]=="ИКТ"
    assert rows[1]["cells"][0]=="Иванов Пётр"
    assert rows[2]["part"]=="2" and rows[2]["pending"]
    result = blocks([], rows, "2025-09-01", "2026-06-30", {})
    assert len(result[0]["staff"])==1
    assert result[2]["parts"][0]["count"]==0


def test_science_sections_and_filter():
    rows = science(sample())
    result = blocks(rows*2, [], "2025-09-01", "2026-06-30", {})
    assert len(result)==11
    assert len(result[3]["parts"][2]["rows"])==2
    assert result[3]["parts"][2]["count"]==0
    assert [p["count"] for p in result[5]["parts"]]==[1,0,1]
    assert all(not p["rows"] for s in result[7:] for p in s["parts"])
    assert not result[4]["parts"][0]["rows"]
    assert len(rows)==5


def test_old_layout():
    prefix = [""]*5
    rows = science(book(prefix+["Подготовка учебно-методических пособий"],
        prefix+["№","Автор","Название","Срок исполнения"],
        prefix+[1,"Автор А.А.","Программирование","Опубликовано 01.2022"],
        prefix+["1. Публикации"], prefix+[1,"Автор А.А.","Не пособие",2022],title="за 2022"))
    assert len(rows)==1 and rows[0]["start"]=="2022-01-01"


def test_student_collection_and_completion_date():
    rows = science(book(["Статьи студентов или со студентами"],
        [None, "Статьи в сборник Студенческой конференции 2026"],
        [None, "Автор", "Название статьи", "Научный руководитель"],
        [None, "Иванов А.А.", "Статья", "Иванова И.И."],
        ["Повышение квалификации"],
        [1, "Иванова И.И.", "Курс", "ИКТ", "Пермь", "01.01.2026-01.08.2026"]))
    sections = blocks(rows, [], "2025-09-01", "2026-06-30", {})
    assert not sections[2]["parts"][0]["rows"]
    assert len(sections[5]["parts"][2]["rows"])==1
    assert not sections[5]["parts"][2]["count"]


@patch("elibrary.umr_views.helios", return_value={"date":"", "rows":[]})
class UmrTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="umr_user")
        self.client.force_login(self.user)
        self.base = {"start":"2025-09-01", "end":"2026-06-30", "revision":"0"}

    def test_scope_and_word(self, site):
        self.assertContains(self.client.get("/umr/"), 'class="panel umr-section"', count=11)
        response = self.client.post("/umr/", {**self.base, "science":[sample(),sample()]})
        self.assertEqual(response.status_code, 302)
        ws = UmrWorkspace.objects.get(owner=self.user)
        self.assertEqual(len(ws.records), 5)
        payload = {**self.base, "revision":"1", "note_9":"Встреча со школьниками",
                   "extra_10":book(["Школа","Число"],["Гимназия",15]), "action":"download"}
        response = self.client.post("/umr/", payload)
        doc = Document(BytesIO(response.content))
        text = "\n".join(p.text for p in doc.paragraphs)
        grid = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
        self.assertIn("Встреча со школьниками",text)
        self.assertIn("11. Работа со студентами",text)
        self.assertIn("Гимназия", grid)
        self.assertNotIn("Другой доклад",grid)
        self.assertNotIn("Рукопись",text)
        self.assertIn("Статья студента",grid)
        self.assertEqual(NirEntry.objects.count(),0)
        self.client.post("/umr/",{**self.base, "revision":"2", "start":"2026-01-01"})
        self.assertNotContains(self.client.get("/umr/"),"Гимназия")
        self.client.post("/umr/",{**self.base, "revision":"3"})
        self.assertContains(self.client.get("/umr/"),"Гимназия")
        self.client.force_login(get_user_model().objects.create_user(username="another"))
        self.assertNotContains(self.client.get("/umr/"), "Гимназия")
        self.client.logout()
        self.assertEqual(self.client.get("/umr/").status_code,302)

    def test_invalid(self, site):
        response = self.client.post("/umr/",{**self.base,"end":"2020-01-01"})
        self.assertContains(response,"Начало периода")
        response = self.client.post("/umr/",{**self.base,"science":book(["Прочее"],["А"])})
        self.assertContains(response,"не найдены разделы")
        self.assertEqual(UmrWorkspace.objects.get(owner=self.user).revision,0)
        with self.assertRaises(ValueError):
            supplement(sample())

    def test_subsection_isolation(self, site):
        payload = {**self.base, "subnote_4.1":"Провели семинар", "target_4":"4.2",
                   "extra_4":book(["Дисциплина","Дата"],["Алгебра","05.03.2026"]), "action":"download"}
        doc = Document(BytesIO(self.client.post("/umr/", payload).content))
        xml = doc._element.xml
        assert xml.index("Провели семинар") < xml.index("4.2. Посещение") < xml.index("Алгебра") < xml.index("4.3. Методические")
        assert xml.count("Алгебра")==1
        assert not UmrWorkspace.objects.get(owner=self.user).records
