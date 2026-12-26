"""Read departmental workbooks and the public PSU staff training list."""
import calendar
import hashlib
import json
import re
import ssl
from datetime import date, datetime
from io import BytesIO
from urllib.parse import urlencode
from zipfile import ZipFile

import httpx
from bs4 import BeautifulSoup
from django.conf import settings
from django.utils import timezone
from openpyxl import load_workbook

DEPT = "Кафедра информационных систем и математических методов в экономике"
URL = "https://helios.psu.ru/pls/www_psu_ru/teacher_trainings?" + urlencode({"p_sdiv_name": DEPT})
CACHE = settings.LOCAL_DIR / "umr-helios.json"
CODES = {
    "ПРОФ": "Профиль дисциплин", "ИКТ": "Цифровые компетенции", "ОБР": "Учебный процесс",
    "ПЕД": "Педагогика и психология", "ИНКЛ": "Инклюзия", "НИР": "Научная работа",
    "УПР": "Управление", "НТИ": "Предпринимательство", "ИНЯЗ": "Иностранный язык",
    "ПП": "Первая помощь", "ГОЧС": "ГО и ЧС", "КОРР": "Противодействие коррупции",
    "ТЕРР": "Противодействие терроризму",
}
MONTHS = "январ феврал март апрел ма[йяе] июн июл август сентябр октябр ноябр декабр".split()
YEAR = r"(?<!\d)(?:19|20)\d{2}(?!\d)"


def clean(x):
    if x is None:
        return ""
    if isinstance(x, datetime):
        return x.strftime("%d.%m.%Y")
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return " ".join(str(x).split())


def dates(value, fallback):
    """Return earliest/latest possible dates and precision, without inventing a day."""
    text = value.lower().replace("ё", "е").split("(опубликовано)")[0]
    years = re.findall(YEAR, text)
    year = int(years[0]) if years else fallback
    if not year:
        return None
    points = []
    precision = "day"
    for m in re.finditer(r"(?<![\d.])(?:(\d{1,2})\s*[-–—]\s*)?(\d{1,2})[./](\d{1,2})[./]((?:19|20)\d\d)(?!\d)", text):
        first, day, month, y = m.groups()
        points.extend([(int(y), int(month), int(first or day)), (int(y), int(month), int(day))])
    if not points:
        for m in re.finditer(r"(?:(?:(\d{1,2})\s*[-–—]\s*)?(\d{1,2})\s+)?\b(" + "|".join(MONTHS) + r")[а-я]*\b(?:\s+((?:19|20)\d\d))?", text):
            first, day, word, y = m.groups()
            if not day:
                precision = "month"
            month = next(i for i, pattern in enumerate(MONTHS, 1) if re.fullmatch(pattern, word))
            points.extend([(int(y or year), month, int(first or day or 1)),
                           (int(y or year), month, int(day or calendar.monthrange(int(y or year), month)[1]))])
    if not points:
        month = re.search(r"(?<!\d)(0?[1-9]|1[0-2])\.(?:19|20)\d\d\b", text)
        if month:
            precision = "month"
            n = int(month[1])
            points = [(year, n, 1), (year, n, calendar.monthrange(year, n)[1])]
    try:
        if points:
            return date(*min(points)), date(*max(points)), precision
    except ValueError:
        pass
    return date(year, 1, 1), date(int(years[-1]) if years and int(years[-1])>=year else year, 12, 31), "year" if years else "sheet"


def course_code(topic):
    checks = [
        ("ИНКЛ", "инклюз|ограниченными возможностями здоровья"), ("КОРР", "коррупц"),
        ("ТЕРР", "террори|экстремиз"), ("ПП", "первой помощи|первая помощь|первую помощь"),
        ("ГОЧС", "гражданской оборон|чрезвычайн|гражданская оборона"),
        ("ИНЯЗ", "английск.{0,5} язык|иностранн.{0,5} язык"),
        ("ИКТ", r"\bикт\b|информационно-коммуникацион|цифров.{0,6} компетенц|электронной информационно"),
        ("ПЕД", "педагогик|психолог|тьютор"), ("ОБР", "организаци.{0,3} образовательн|организаци.{0,3} учебн"),
        ("НТИ", "технологическ.{0,5} предпринимательств"), ("НИР", "организаци.{0,3} научн"),
        ("УПР", "экспертн.{0,5} деятельност|управление университет"),
    ]
    return next((c for c, pattern in checks if re.search(pattern, topic.lower())), "")


def record(part, cells, when, fallback, source, *, pending="", position=""):
    span = dates(when, fallback)
    if not span:
        return None
    start, end, precision = span
    raw = json.dumps([part, [clean(c).casefold() for c in cells], str(start), str(end)], ensure_ascii=False)
    return dict(id=hashlib.sha256(raw.encode()).hexdigest()[:20], part=part, cells=cells,
                start=start.isoformat(), end=end.isoformat(), precision=precision, source=source,
                pending=pending, position=position, code=course_code(cells[1]) if part=="3" else "")


def parse_helios(raw):
    soup = BeautifulSoup(raw, "html.parser", from_encoding="windows-1251" if isinstance(raw, bytes) and b"1251" in raw.lower() else None)
    if DEPT.casefold() not in soup.get_text(" ", strip=True).casefold():
        raise ValueError("Не удалось подтвердить кафедру на странице ПГНИУ.")
    result = []
    name = role = ""
    for tr in soup.select("table tr"):
        cols = [clean(c.get_text(" ", strip=True)) for c in tr.find_all("td", recursive=False)]
        if len(cols) == 5:
            name, role = cols[:2]
        if not name or len(cols) not in (3, 5) or not re.fullmatch(YEAR, cols[-3]):
            continue
        year, hours, topic = cols[-3:]
        result.append(record("3", [name, topic, year, hours], year, None, "ПГНИУ", position=role))
        if topic.lower().startswith("стажировка"):
            result.append(record("2", [name, topic, year], year, None, "ПГНИУ",
                                 pending="Уточните, направлялся ли преподаватель для преподавания."))
    if not result:
        raise ValueError("На странице ПГНИУ не удалось прочитать курсы.")
    return result


def helios(refresh=False):
    if refresh:
        response = httpx.get(URL, timeout=15, verify=ssl.create_default_context())
        response.raise_for_status()
        data = {"date": timezone.localdate().isoformat(), "rows": parse_helios(response.content)}
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE)
        return data
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"date": "", "rows": []}


def sheets(upload):
    if not upload.name.lower().endswith(".xlsx") or upload.size > 8*1024*1024:
        raise ValueError("Выберите книгу .xlsx размером до 8 МБ.")
    raw = upload.read()
    try:
        with ZipFile(BytesIO(raw)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 32*1024*1024:
                raise ValueError("Слишком большая книга Excel.")
        book = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
        try:
            if len(book.worksheets) > 30:
                raise ValueError("Поддерживается до 30 листов.")
            for sheet in book:
                rows = []
                for n, row in enumerate(sheet.iter_rows(max_col=32, values_only=True), 1):
                    if n > 10000:
                        raise ValueError("Поддерживается до 10 000 строк на лист.")
                    if any(x is not None for x in row):
                        rows.append((n, [clean(x) for x in row]))
                yield sheet.title, rows
        finally:
            book.close()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Не удалось прочитать книгу. Проверьте формат Excel.") from exc


def heading(value):
    text = re.sub(r"^\d+\.\s*", "", value.casefold()).strip()
    for stem, part in (
        ("подготовка учебно-методических", "4.3"), ("статьи студентов", "6.3"),
        ("студенты", "6.3"), ("участие в конференциях", "6.1"),
        ("повышение квалификации", "3"), ("проведение конференций", "5"),
        ("методические семинары (за", "6.2"), ("методические семинары кафедры", "4.1"),
        ("посещение занятий", "4.2"), ("мобильность ппс", "2"),
        ("мобильность профессорско", "2"), ("состав ппс", "1"), ("профессорско-преподавательский состав", "1"),
        ("оценка качества выпуска", "7"), ("статьи в ", "-"), ("статьи, опубликованные", "-"),
        ("статьи другие", "-"), ("публикации", "-"), ("монографии", "-"), ("работа по грантам", "-"),
        ("патенты", "-"), ("программы для эвм", "-"), ("прочие статьи", "-"),
    ):
        if text.startswith(stem):
            return part
    return ""


def science(upload):
    collected = []
    for title, rows in sheets(upload):
        year_match = re.search(YEAR, title)
        year = int(year_match[0]) if year_match else None
        part, base, deadline, student_list = heading(title), 0, 3, False
        for n, row in rows:
            # The 2022 sheet has five extra tracking columns to the left.
            pos = 5 if year == 2022 and (row[5] and heading(row[5]) or base == 5) else 0
            section = heading(row[pos])
            if not section and sum(map(bool, row)) == 1 and heading(next(x for x in row if x)) == "-" and not row[1].lower().startswith("статьи в сборник студенческой"):
                section = "-"
            if section:
                part, base, deadline, student_list = section, pos, 3, False
                continue
            if not part or part == "-":
                continue
            r = row[base:]
            if r[0].startswith("№") or (not r[0] and r[1].lower() in {"фио преподавателя", "автор", "авторы", "фио"}):
                deadline = next((i for i,c in enumerate(r) if "срок исполнения" in c.lower()), 3)
                student_list = part=="6.3" and "руководитель" in r[3].lower()
                continue
            if not r[1] or not r[2]:
                continue
            who, what = r[1:3]
            pending = ""
            if part=="4.3":
                when = r[deadline]
                cells = [who, what]
            elif part=="6.3":
                when = "" if student_list else r[3]
                if year == 2022 and r[6]:
                    what += " " + r[6]
                cells = [who, what]
            elif part=="6.1":
                when = r[4]
                cells = [who, what, r[3], when]
            elif part=="3":
                when = r[5]
                cells = [who, r[3] or what, when, what]
                if len(set(re.findall(YEAR, when))) > 1 and year and str(year) != re.findall(YEAR, when)[-1]:
                    pending = "Год окончания курса отличается от года листа. Сверьте удостоверение."
            elif part in {"1", "7"}:
                when, cells = r[4], r[1:4]
            elif part=="4.2":
                when, cells = r[6], r[1:6]
            else:
                when, cells = r[3], [who, what, r[3]]
            if re.search(r"не издан|не выш[её]л|жд[её]м|принято в|сдано в рио|на реценз|в рио\b|в печати", " ".join(r[3:7]), re.I):
                pending = "Проверьте статус публикации."
            if what.startswith("http"):
                pending = "Указана только ссылка."
            item = record(part, cells, when, year, f"{title} · строка {n}", pending=pending)
            if item:
                collected.append(item)
    if not collected:
        raise ValueError("В книге не найдены разделы отчёта по науке с данными и годом.")
    return collected


def supplement(upload):
    """A dedicated, period-specific small table. Never write through to the main dataset."""
    for title, rows in sheets(upload):
        if not rows:
            continue
        if any(heading(r[0]) or heading(r[5]) for _, r in rows):
            raise ValueError("Для дополнения выберите отдельную таблицу только по этому пункту.")
        if len(rows) > 501:
            raise ValueError("В дополнении допускается до 500 строк.")
        used = [i for i in range(32) if any(r[i] for _, r in rows)]
        if len(used)>8:
            raise ValueError("Для дополнения оставьте до 8 столбцов.")
        table = [[r[i] for i in used] for _, r in rows]
        if len(table)<2 or not all(table[0]):
            raise ValueError("В первой строке нужны названия столбцов, ниже — данные.")
        return {"name": upload.name, "table": table}
    raise ValueError("В дополнении нет строк.")
