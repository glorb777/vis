"""Downloadable reports built from the same run and article result records.

These functions perform no network or filesystem operations. Untrusted spreadsheet
values are explicitly stored as text, including strings starting with '='.
"""

from collections import Counter
from io import BytesIO
import re

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.oxml.ns import qn
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from .categories import PUBLICATIONS, result_category


STATUS_LABELS = {
    "confirmed": "Подтверждено",
    "review": "Ручная проверка",
    "not_found": "ПГНИУ не выявлен",
    "insufficient": "Недостаточно данных",
}
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _text(value):
    if value is None:
        return "—"
    if isinstance(value, (tuple, list)):
        value = "; ".join(str(part) for part in value)
    return _CONTROL.sub("", str(value)) or "—"


def _status(result):
    return result.get("status") if result.get("status") in STATUS_LABELS else "insufficient"


def _score(result):
    value = result.get("score")
    if _status(result) == "insufficient":
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100 else None


def _category(result):
    score = _score(result)
    if score is None:
        return "Оценка не рассчитана"
    if result.get("category"):
        return _text(result["category"])
    if score == 100:
        return "Явное совпадение"
    if score >= 70:
        return "Вероятное совпадение"
    if score >= 30:
        return "Сомнительное совпадение"
    return "Отсутствие совпадения"


def _summary(results):
    counts = Counter(_status(result) for result in results)
    return [("Всего записей в отчёте", len(results))] + [
        (label, counts[status]) for status, label in STATUS_LABELS.items()
    ]


def _metadata(run, results):
    complete = bool(run.get("source_complete", False))
    mode = _text(run.get("source_mode"))
    rows = [
        ("Автор", _text(run.get("author_name"))),
        ("AuthorID", _text(run.get("author_id"))),
        ("Кафедра", "ИСММЭ"),
        ("Период", f"{_text(run.get('start_year'))}–{_text(run.get('end_year'))}"),
        ("Дата формирования", _text(run.get("created_at"))),
        ("Источник", "eLibrary"),
        ("Режим источника", {"demo": "Сохранённый пример пользователя", "upload": "Загруженные HTML-страницы", "live": "Сетевой сбор без авторизации", "authenticated":"Сбор через подключённую сессию eLibrary", "cache":"Сохранённый профиль автора"}.get(mode, mode)),
        ("Полнота сбора", "Полный по данным запуска" if complete else "Неполный сбор — полнота выборки не подтверждена"),
    ]
    if mode.lower() in {"demo", "sample", "fixture", "fixtures", "offline", "test", "демо"}:
        rows.append(("Ограничение режима", "Демонстрационные данные. Получение актуальных страниц eLibrary этим запуском не подтверждено."))
    rows.extend(_summary(results))
    rows.append(("Шкала оценки", "0/25/50/100 — уровни подтверждения автора и ПГНИУ, не вероятность. Отсутствие оценки обозначено знаком —."))
    warnings = run.get("warnings") or []
    if isinstance(warnings, str):
        warnings = [warnings]
    rows.extend(("Предупреждение", _text(warning)) for warning in warnings)
    rows.extend(
        (f"Статья {_text(result.get('id'))}", _text(result.get("explanation")))
        for result in results if _status(result) == "insufficient"
    )
    return rows


HEADERS = [
    "Автор", "AuthorID", "Публикация", "ID eLibrary", "Год", "Ссылка",
    "Исходная аффилиация", "Результат проверки", "Оценка уверенности, %",
    "Категория FL", "Пояснение", "Связь с автором подтверждена",
    "Тип публикации",
]


def _article_row(run, result):
    return [
        _text(run.get("author_name")), _text(run.get("author_id")),
        _text(result.get("title")), _text(result.get("id")),
        result.get("year") if isinstance(result.get("year"), int) else _text(result.get("year")),
        _text(result.get("url")), _text(result.get("affiliation")),
        STATUS_LABELS[_status(result)], _score(result) if _score(result) is not None else "—",
        _category(result), _text(result.get("explanation")),
        "Да" if result.get("author_verified") else "Нет или не установлена",
        _text(result.get("type_label") or PUBLICATIONS[result_category(result)]),
    ]


def _write_rows(sheet, headers, rows, widths):
    # Assigning an '=' string normally creates a formula in openpyxl. Force its
    # OOXML type to string after assignment so the original value stays intact.
    for row_index, values in enumerate([headers, *rows], start=1):
        for column_index, value in enumerate(values, start=1):
            cell = sheet.cell(row_index, column_index, value)
            if isinstance(value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if row_index == 1:
                cell.font = Font(bold=True, color="000000")
                cell.fill = PatternFill("solid", fgColor="E8EEF4")
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.zoomScale = 85
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def make_xlsx(run: dict, results: list[dict]) -> bytes:
    """Return XLSX bytes, preserving incomplete and failed-card records."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Результаты"
    widths = [27, 16, 58, 17, 11, 46, 65, 26, 22, 28, 75, 27, 35]
    _write_rows(sheet, HEADERS, [_article_row(run, result) for result in results], widths)
    manual = workbook.create_sheet("Ручная проверка")
    manual_results = [
        result for result in results
        if _status(result) in {"review", "insufficient"} or not result.get("author_verified")
    ]
    _write_rows(
        manual, HEADERS + ["Решение проверяющего", "Комментарий"],
        [_article_row(run, result) + ["", ""] for result in manual_results],
        widths + [30, 60],
    )
    params = workbook.create_sheet("Параметры и ошибки")
    _write_rows(params, ["Параметр", "Значение"], _metadata(run, results), [38, 110])
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _label(document, label, value):
    paragraph = document.add_paragraph()
    paragraph.add_run(f"{label}: ").bold = True
    paragraph.add_run(_text(value))
    return paragraph


def make_docx(run: dict, results: list[dict]) -> bytes:
    """Return a readable DOCX with full affiliations and honest source status."""
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.7)
    section.left_margin = section.right_margin = Inches(0.8)
    for name, size in [("Normal", 11), ("Title", 20), ("Heading 1", 15), ("Heading 2", 12)]:
        style = document.styles[name]
        style.font.name = "Arial"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.paragraph_format.space_after = Pt(6)
    document.styles["Normal"].paragraph_format.line_spacing = 1.12
    # The bundled default template may carry a blue border under Title.
    for style in document.styles:
        props = style.element.find(qn('w:pPr'))
        if props is not None:
            for border in list(props.findall(qn('w:pBdr'))):
                props.remove(border)
    document.add_heading("Отчёт о проверке аффилиации автора", level=0)
    document.add_paragraph(
        "Проверка связи выбранного автора с ПГНИУ в отдельных публикациях. "
        "Результат основан на сведениях и полноте источника, указанных ниже."
    )
    metadata = _metadata(run, results)
    for label, value in metadata[:8]:
        _label(document, label, value)
    for label, value in metadata[8:]:
        if label == "Ограничение режима":
            _label(document, label, value)
    document.add_heading("Сводка проверки", level=1)
    for label, value in _summary(results):
        _label(document, label, value)
    document.add_paragraph(
        "Оценка 0/25/50/100 % отражает признаки совпадения, а не статистическую вероятность. "
        "Знак — означает, что достоверных данных для оценки недостаточно. "
        "Вероятные, сомнительные и неполные записи требуют ручной проверки."
    )
    warnings = run.get("warnings") or []
    if isinstance(warnings, str):
        warnings = [warnings]
    if warnings:
        document.add_heading("Ограничения и предупреждения", level=1)
        for warning in warnings:
            document.add_paragraph(_text(warning))
    document.add_heading("Результаты по публикациям", level=1)
    if not results:
        document.add_paragraph(
            "В результирующем реестре нет статей. При неполном сборе это не подтверждает отсутствие публикаций."
        )
    for index, result in enumerate(results, start=1):
        document.add_heading(f"{index}  {_text(result.get('title'))}", level=2)
        for label, value in [
            ("ID eLibrary", result.get("id")), ("Год", result.get("year")),
            ("Авторы", result.get("authors")), ("Журнал", result.get("journal")),
            ("Тип публикации", result.get("type_label") or PUBLICATIONS[result_category(result)]),
            ("Исходная аффилиация выбранного автора", result.get("affiliation")),
            ("Связь с выбранным автором", "Подтверждена" if result.get("author_verified") else "Не установлена"),
            ("Результат проверки", STATUS_LABELS[_status(result)]),
            ("Оценка уверенности", f"{_score(result)} %" if _score(result) is not None else "—"),
            ("Категория оценки", _category(result)),
            ("Пояснение", result.get("explanation")), ("Источник статьи", result.get("url")),
        ]:
            _label(document, label, value)
    document.add_heading("Ручная проверка", level=1)
    manual = [result for result in results if _status(result) in {"review", "insufficient"} or not result.get("author_verified")]
    if manual:
        document.add_paragraph(
            "Проверьте исходную аффилиацию, связь автора с организацией и пояснение. "
            "Решение и комментарий можно записать в соответствующих колонках листа «Ручная проверка» Excel."
        )
        for result in manual:
            document.add_paragraph(f"{_text(result.get('id'))} — {_text(result.get('title'))}")
    else:
        document.add_paragraph("Записей, направленных на ручную проверку, нет.")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()
