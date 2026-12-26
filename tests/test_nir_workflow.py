from datetime import date
from io import BytesIO
from unittest.mock import patch
import uuid

import pytest
import httpx
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from docx import Document
from openpyxl import Workbook

from elibrary.models import AuthorCache, CheckJob, NirApiSettings, NirEntry, NirStudent, Teacher
from elibrary.services import process_job


def xlsx():
    book = Workbook()
    staff = book.active
    staff.title = "ИСММЭ"
    staff.append(["ФИО", "AuthorID"])
    staff.append(["Иванов Иван Иванович", "42"])
    students = book.create_sheet("Студенты")
    students.append(["ФИО", "AuthorID"])
    students.append(["Петрова Анна Сергеевна", "99"])
    works = book.create_sheet("Работы")
    works.append(["Тип", "Название", "Участники", "Описание"])
    works.append(["Доклад", "Доклад по статистике", "Иванов И. И.; Петрова А.С.; Внешний А.А.", ""])
    works.append(["Организованные мероприятия", "Кафедральный семинар", "", ""])
    out = BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.django_db
def test_excel_to_nir_template_with_saved_publications_and_student_matches(client):
    user = get_user_model().objects.create_user(username="report-owner")
    client.force_login(user)
    for _ in range(2):
        response = client.post("/excel/", {"year": 2024, "return_to": "nir", "xlsx": SimpleUploadedFile("input.xlsx", xlsx())})
        assert response.status_code == 302
    assert NirStudent.objects.count() == 1 and NirEntry.objects.count() == 2
    assert not Teacher.objects.filter(pk="99").exists()
    teacher = Teacher.objects.get(pk="42")
    job = CheckJob.objects.create(owner=user, request_key=uuid.uuid4(), parameters={
        "author_id": "42", "source_mode": "authenticated", "publication_scope": "all",
    })
    AuthorCache.objects.create(owner=user, teacher=teacher, start_year=2024, end_year=2026,
        cached_at=timezone.now(), latest_job=job, source_complete=True, results=[
            {"id":"101", "title":"Статья из базы", "year":2024, "status":"confirmed", "publication_type":"journal_article",
             "url":"https://elibrary.ru/item.asp?id=101", "authors":"Иванов И.И., Петрова А.С."},
            {"id":"102", "title":"Не включать", "year":2024, "status":"review", "publication_type":"journal_article"},
        ])
    report = client.get("/nir/?year=2024&author=42&tab=students")
    assert "Петрова Анна Сергеевна" in report.content.decode()
    assert "Доклад по статистике" in report.content.decode()
    assert "Роль не подтверждена" in report.content.decode()
    assert "Не включать" not in report.content.decode()
    word = client.get("/nir/download/?year=2024")
    assert word.status_code == 200
    document = Document(BytesIO(b"".join(word.streaming_content)))
    assert "2024" in document.paragraphs[0].text
    assert len(document.tables) == 6
    assert "Статья из базы" in "\n".join(row.cells[1].text for row in document.tables[1].rows)
    assert "Кафедральный семинар" in document.tables[2].cell(0,1).text
    assert "Петрова Анна Сергеевна" in document.tables[3].cell(0,1).text
    assert any("Статья из базы" in row.cells[1].text for row in document.tables[4].rows)
    assert all("{{" not in cell.text and "{%" not in cell.text for t in document.tables for row in t.rows for cell in row.cells)


@pytest.mark.django_db
def test_all_publications_and_subtab_use_full_card_category(client):
    user = get_user_model().objects.create_user(username="search-owner")
    client.force_login(user)
    teacher = Teacher.objects.create(author_id="42", name="Иванов Иван Иванович")
    year = date.today().year
    item = {"id":"101", "title":"Материалы", "year": year, "publication_type":"other", "url":"https://elibrary.ru/item.asp?id=101"}
    card = {**item, "publication_type":"proceedings", "authors":[], "affiliations":[]}
    job = CheckJob.objects.create(owner=user, request_key=uuid.uuid4(), parameters={
        "author_id": teacher.pk, "author_name": teacher.name, "publication_scope":"all", "view_category":"proceedings",
        "source_mode":"upload", "start_year":year, "end_year":year,
    }, payload={"pages":[{"items":[item],"page":1,"has_next":False}],"articles":{"101":card}})
    process_job(job)
    assert "Материалы</a>" in client.get(f"/checks/{job.pk}/").content.decode()
    assert "Материалы</a>" not in client.get(f"/checks/{job.pk}/?type=journal_article").content.decode()


@pytest.mark.django_db
def test_deepseek_suggests_description_and_requires_explicit_save(client):
    user = get_user_model().objects.create_user(username="ai-owner")
    client.force_login(user)
    entry = NirEntry.objects.create(owner=user, year=2024, source_key="r1", category="conference",
        title="Доклад по статистике", participants=["Имя не отправляется"])
    with patch("elibrary.deepseek.ask", return_value={"analysis":"Факты об участии требуют проверки", "description":"Доклад о статистике"}) as ask:
        result = client.post("/nir/analyze/", {"year":2024, "entry":entry.pk}, follow=True)
    assert ask.call_args.args[0] == {"year":2024, "category":"Участие в конференциях", "title":entry.title, "description":""}
    entry.refresh_from_db()
    assert entry.description == ""
    client.post("/nir/apply/", {"year":2024, "proposal":result.context["analysis"]["proposal"]})
    entry.refresh_from_db()
    assert entry.description == "Доклад о статистике"


@pytest.mark.django_db
def test_separate_excel_imports_only_change_the_chosen_directory(client):
    user = get_user_model().objects.create_user(username="xlsx-owner")
    client.force_login(user)
    staff_response = client.post("/excel/teachers/", {"xlsx": SimpleUploadedFile("input.xlsx", xlsx())})
    assert staff_response.status_code == 302
    assert list(Teacher.objects.values_list("pk", flat=True)) == ["42"]
    assert not NirStudent.objects.exists() and not NirEntry.objects.exists()

    book = Workbook()
    book.active.append(["Фамилия, имя, отчество"])
    book.active.append(["Петрова Анна Сергеевна"])
    out = BytesIO()
    book.save(out)
    student_response = client.post("/excel/students/", {
        "year": 2025, "return_to": "nir", "xlsx": SimpleUploadedFile("students.xlsx", out.getvalue()),
    })
    assert student_response.status_code == 302
    assert NirStudent.objects.get(owner=user).year == 2025
    assert Teacher.objects.count() == 1 and not NirEntry.objects.exists()


@pytest.mark.django_db
def test_custom_api_generates_three_lines_and_exports_them_in_word(client, monkeypatch):
    user = get_user_model().objects.create_user(username="intro-owner")
    client.force_login(user)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "configured-key-for-deepseek")
    lines = ["В отчёте обобщена научная работа кафедры за 2024 год.",
             "В сводку вошли материалы, сохранённые в системе.",
             "Данные представлены по направлениям научной работы."]
    endpoint = "https://api.example.org/v1"
    request = {"year": 2024, "endpoint": endpoint, "model": "test-model"}
    with patch("elibrary.introduction.httpx.post") as post:
        response = client.post("/nir/introduction/", {**request, "action": "save"})
        assert response.status_code == 302
        post.assert_not_called()
        post.return_value = httpx.Response(200, json={"choices": [{"message": {"content": "\n".join(lines)}}]},
                                           request=httpx.Request("POST", endpoint))
        response = client.post("/nir/introduction/", {**request, "action": "generate"}, follow=True)
        assert response.status_code == 200
        assert post.call_args.args == (endpoint + "/chat/completions",)
        assert post.call_args.kwargs["headers"] == {}
        assert post.call_args.kwargs["follow_redirects"] is False
    assert NirApiSettings.objects.get(owner=user).model == "test-model"
    assert "configured-key-for-deepseek" not in response.content.decode()
    assert response.context["introduction"] == lines
    word = client.get("/nir/download/?year=2024")
    paragraphs = [paragraph.text for paragraph in Document(BytesIO(b"".join(word.streaming_content))).paragraphs]
    intro = paragraphs.index("Введение")
    assert paragraphs[intro + 1].splitlines() == lines
    assert lines[0] not in client.get("/nir/?year=2025").content.decode()
