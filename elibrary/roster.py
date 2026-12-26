"""Read-only import of staff names and eLibrary identifiers from XLSX.

Missing and invalid identifiers are skipped, never replaced with SPIN codes.
An empty department remains empty unless explicitly present in a column or
an unambiguous department worksheet title. The source workbook is never saved.
"""

from io import BytesIO
import math
from pathlib import Path
import re
import unicodedata
from urllib.parse import parse_qs, urlparse

from openpyxl import load_workbook


def _clean(value):
    if value is None or isinstance(value, bool):
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = " ".join(text.split())
    return "" if text.startswith(("=", "+", "@", "-")) else text


def _key(value):
    return re.sub(r"[^a-zа-я0-9]", "", _clean(value).casefold().replace("ё", "е"))


def _identifier(value):
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ""
        value = int(value)
    text = _clean(value)
    if text.startswith(("http://", "https://")):
        parsed = urlparse(text)
        if parsed.hostname not in {"elibrary.ru", "www.elibrary.ru"}:
            return ""
        parameters = {key.casefold(): values for key, values in parse_qs(parsed.query).items()}
        text = next(iter(parameters.get("authorid", [])), "")
    text = re.sub(r"^author\s*id\s*[:=]?\s*", "", text, flags=re.I)
    text = re.sub(r"\s+", "", text)
    if re.fullmatch(r"[0-9]+\.0+", text):
        text = text.split(".", 1)[0]
    if not re.fullmatch(r"[0-9]+", text):
        return ""
    return str(int(text)) if int(text) > 0 else ""


def _header(row):
    columns = {}
    for index, value in enumerate(row):
        key = _key(value)
        if key in {"фио", "фамилияимяотчество", "фамилияио", "преподаватель", "сотрудник", "name", "fullname"}:
            columns["name"] = index
        elif key in {"authorid", "idавтора", "идентификаторавтора", "ринцauthorid", "authoridринц", "ссылканапрофиль", "профильelibrary", "id"}:
            columns["author_id"] = index
        elif key in {"кафедра", "подразделение", "department"}:
            columns["department"] = index
        elif key in {"фамилия", "surname", "lastname"}:
            columns["surname"] = index
        elif key in {"имя", "firstname"}:
            columns["first_name"] = index
        elif key in {"отчество", "patronymic", "middlename"}:
            columns["patronymic"] = index
    if "author_id" in columns and ("name" in columns or {"surname", "first_name"} <= columns.keys()):
        return columns
    return None


def _department_from_sheet(title):
    title = _clean(title)
    if title.casefold().startswith("кафедра "):
        return title
    if re.fullmatch(r"[A-ZА-ЯЁ]{3,12}", title):
        return title
    return ""


def load_roster(source: str | Path | bytes, *, ignore_sheets=()) -> list[dict]:
    """Import a path or uploaded bytes, combining recognized sheets safely.

    Identical repeated IDs are deduplicated. Conflicting names for one ID raise
    ValueError so a later row cannot silently change the identity being checked.
    A valid header with no usable data returns an empty list; an unrecognized
    workbook raises ValueError with an actionable message.
    """
    stream = BytesIO(source) if isinstance(source, bytes) else source
    workbook = load_workbook(stream, read_only=True, data_only=True)
    records, positions = [], {}
    found_header = False
    try:
        for sheet in workbook:
            if _key(sheet.title) in ignore_sheets:
                continue
            columns = None
            default_department = _department_from_sheet(sheet.title)
            for row in sheet.iter_rows(values_only=True):
                new_header = _header(row)
                if new_header:
                    columns = new_header
                    found_header = True
                    continue
                if columns is None:
                    continue
                def get(field):
                    index = columns.get(field)
                    return row[index] if index is not None and index < len(row) else None
                author_id = _identifier(get("author_id"))
                if not author_id:
                    continue
                if "name" in columns:
                    name = _clean(get("name"))
                else:
                    name = " ".join(part for part in (_clean(get("surname")), _clean(get("first_name")), _clean(get("patronymic"))) if part)
                if not name or not re.search(r"[A-Za-zА-Яа-яЁё]", name):
                    continue
                department = _clean(get("department")) or default_department
                record = {"name": name, "author_id": author_id, "department": department}
                if author_id in positions:
                    previous = records[positions[author_id]]
                    if _key(previous["name"]) != _key(name):
                        raise ValueError(f"Для AuthorID {author_id} указаны разные ФИО; исправьте исходный список")
                    if not previous["department"] and department:
                        previous["department"] = department
                    continue
                positions[author_id] = len(records)
                records.append(record)
    finally:
        workbook.close()
    if not found_header:
        raise ValueError("Не найдены колонки ФИО и AuthorID; проверьте заголовки таблицы")
    return records
