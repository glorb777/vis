"""Validate an XLSX supplement before writing the local database."""
from hashlib import sha256
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import transaction
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .categories import NIR_CATEGORIES, publication_type
from .doi import normalize_doi
from .models import NirEntry, NirStudent, Teacher
from .roster import load_roster


def name_key(name):
    return " ".join(re.findall(r"[^\W\d_]+", name.casefold().replace("ё", "е")))


def split_people(value):
    # Initials in eLibrary results are normally separated by commas.
    return list(dict.fromkeys(p.strip() for p in re.split(r"[;\n,]+", value) if p.strip()))


def work_type(value):
    key = name_key(value)
    for category, label in NIR_CATEGORIES.items():
        if value.lower() == category or key == name_key(label):
            return category
    if key in {"конференция", "доклад", "участие в конференции"}:
        return "conference"
    if key in {"мероприятие", "организация мероприятия"}:
        return "event"
    if key in {"диплом", "награда", "конкурс"}:
        return "award"
    if key in {"нир", "проект", "грант"}:
        return "research"
    if key in {"статья", "журнал"}:
        return "journal_article"
    category = publication_type(value)
    if category not in {"unknown", "other"}:
        return category
    raise ValueError("Неизвестный тип работы. Используйте один из типов, показанных в форме импорта.")


def table_rows(sheet, required):
    rows = sheet.iter_rows(values_only=True, max_col=40, max_row=2002)
    for index, row in enumerate(rows, 1):
        headers = {name_key(str(value)): i for i, value in enumerate(row) if value}
        for alias in ("фамилия имя отчество", "фио студента", "фио обучающегося"):
            if alias in headers:
                headers.setdefault("фио", headers[alias])
        if required <= headers.keys():
            break
        if index >= 15:
            raise ValueError(f"Лист «{sheet.title}» — не найдены обязательные заголовки.")
    else:
        raise ValueError(f"Лист «{sheet.title}» пуст или не содержит заголовков.")
    for number, row in enumerate(rows, index + 1):
        if not any(v is not None and str(v).strip() for v in row):
            continue
        if number > 2000:
            raise ValueError(f"Лист «{sheet.title}» должен содержать до 2000 строк.")
        yield number, {key: str(row[i]).strip() if row[i] is not None else "" for key, i in headers.items()}


def value(row, key, limit, required=False):
    content = row.get(key, "")
    if len(content) > limit or (required and not content):
        raise ValueError(f"Проверьте поле «{key}» (до {limit} символов).")
    return content


def row_year(row, default):
    candidate = row.get("год") or str(default)
    if not re.fullmatch(r"\d{4}", candidate) or not 1900 <= int(candidate) <= 2100:
        raise ValueError("Укажите год четырьмя цифрами.")
    return int(candidate)


def parse_student(row, default):
    name = value(row, "фио", 250, True)
    key = name_key(name)
    if len(key.split()) < 2 or any(char.isdigit() for char in name):
        raise ValueError("Укажите фамилию и имя студента.")
    return row_year(row, default), key, name


def parse_entry(row, default):
    year = row_year(row, default)
    category = work_type(value(row, "тип", 120, True))
    title = value(row, "название", 500, True)
    description = value(row, "описание", 4000)
    participants = split_people(value(row, "участники", 3000) or value(row, "авторы", 3000))
    url = value(row, "ссылка", 500)
    if url:
        try:
            URLValidator(schemes=["http", "https"])(url)
        except ValidationError as exc:
            raise ValueError("Ссылка должна начинаться с http:// или https://.") from exc
    role = value(row, "роль", 250)
    degree = value(row, "тип диссертации", 250)
    aspirant = value(row, "аспирант", 250)
    if category == "defense" and (not participants or not role or not degree or not aspirant):
        raise ValueError("Для участия в диссертации нужны участники, роль, тип диссертации и аспирант.")
    code = value(row, "код", 150)
    supplied_doi = value(row, "doi", 550)
    doi = normalize_doi(supplied_doi)
    if not doi and supplied_doi.casefold() not in {"", "-", "—", "нет", "нету"}:
        raise ValueError("В колонке DOI укажите идентификатор вида 10.1234/example или ссылку на doi.org.")
    parts = [category, title.casefold(), *(name_key(p) for p in sorted(participants)), role.casefold(), aspirant.casefold()]
    identity = f"code:{code}" if code else "|".join(parts)
    fields = {
        "category": category, "title": title, "description": description,
        "participants": participants, "source_url": url, "role": role,
        "degree": degree, "aspirant": aspirant,
    }
    if supplied_doi:
        fields["doi"] = doi
    return year, sha256(identity.encode()).hexdigest(), fields


def import_xlsx(owner, raw, default_year, *, kind="all"):
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("Таблица Excel должна быть не больше 8 МБ.")
    try:
        with ZipFile(BytesIO(raw)) as archive:
            if sum(part.file_size for part in archive.infolist()) > 30 * 1024 * 1024:
                raise ValueError("Таблица Excel слишком велика после распаковки.")
        workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, KeyError, OSError) as exc:
        raise ValueError("Не удалось прочитать Excel. Загрузите файл .xlsx.") from exc

    students, entries = [], []
    try:
        student_sheets = [s for s in workbook if name_key(s.title) == "студенты"]
        if kind == "students" and not student_sheets and len(workbook.worksheets) == 1:
            student_sheets = workbook.worksheets
        selected = []
        if kind in {"all", "students"}:
            selected.extend((sheet, True) for sheet in student_sheets)
        if kind in {"all", "works"}:
            selected.extend((sheet, False) for sheet in workbook if name_key(sheet.title) == "работы")
        for sheet, is_student in selected:
            required = {"фио"} if is_student else {"тип", "название"}
            for line, row in table_rows(sheet, required):
                try:
                    if is_student:
                        students.append(parse_student(row, default_year))
                    else:
                        entries.append(parse_entry(row, default_year))
                except ValueError as exc:
                    raise ValueError(f"Лист «{sheet.title}», строка {line}. {exc}") from exc
    finally:
        workbook.close()
    teachers = []
    if kind in {"all", "teachers"}:
        try:
            teachers = load_roster(raw, ignore_sheets={"студенты", "работы"})
        except ValueError as exc:
            if not str(exc).startswith("Не найдены колонки"):
                raise
    if not (teachers or students or entries):
        errors = {
            "teachers": "В таблице преподавателей нужны строки с ФИО и AuthorID.",
            "students": "Нужен лист «Студенты» или файл с одним листом с колонкой «ФИО».",
            "works": "Нужен лист «Работы» с колонками «Тип» и «Название».",
        }
        raise ValueError(errors.get(kind, "Нет данных для импорта. Нужны ФИО с AuthorID, лист «Студенты» или лист «Работы»."))
    if any(len(t["name"]) > 250 or len(t["department"]) > 250 for t in teachers):
        raise ValueError("ФИО преподавателя и название кафедры должны быть до 250 символов.")
    with transaction.atomic():
        for teacher in teachers:
            defaults = {"name": teacher["name"]}
            if teacher["department"]:
                defaults["department"] = teacher["department"]
            Teacher.objects.update_or_create(author_id=teacher["author_id"], defaults=defaults)
        for year, key, name in students:
            NirStudent.objects.update_or_create(owner=owner, year=year, name_key=key, defaults={"name": name})
        for year, key, fields in entries:
            NirEntry.objects.update_or_create(owner=owner, year=year, source_key=key, defaults=fields)
    return len(teachers), len(students), len(entries)
