"""Build the eleven sections once for both preview and Word."""
from collections import Counter
from datetime import date
from io import BytesIO
import re

from django.conf import settings
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH

from .umr_data import CODES

SECTIONS = [
    ("Профессорско-преподавательский состав кафедры (физических лиц)",
     "Сверьте должности с кадровой справкой. Из штатного расписания внесите категории и ставки, из справки отдела кадров — остепенённость и возрастные показатели.",
     "Должность, категория, ставки и показатели за период"),
    ("Мобильность профессорско-преподавательского состава",
     "По приказам о направлении на стажировку проверьте её цель. Учитывайте только выезды для преподавания.",
     "Число направленных преподавателей, вуз, сроки и цель"),
    ("Повышение квалификации и подготовка научно-педагогических кадров высшей квалификации",
     "Сверьте курсы с удостоверениями. Выберите направление для матрицы последних лет обучения. Курсы без направления попадут в отдельный список.",
     "Дополнительные программы, преподаватели и годы"),
    ("Учебно-методическая работа",
     "Семинары сверьте с протоколами кафедры, посещения — с журналом взаимопосещений, пособия — с выходными данными изданий.",
     "Темы, даты, докладчики, посещённые занятия и выпущенные пособия"),
    ("Проведение конференций",
     "Используйте программы и приказы, в которых кафедра выступает организатором или соорганизатором.",
     "Дата, название, уровень конференции и роль кафедры"),
    ("Участие преподавателей и студентов кафедры в конференциях, семинарах, олимпиадах учебного, учебно-методического, научно-методического характера",
     "Сверьте участие с программами мероприятий, а публикации — со сборниками. Кафедральные семинары относятся к пункту 4.1.",
     "Доклады, внешние методические мероприятия, публикации студентов"),
    ("Оценка качества выпуска по формам обучения",
     "Возьмите сводные ведомости ГЭК по направлениям и формам обучения. Разделите число нужных оценок на число сдававших и умножьте на 100.",
     "Направление, доля оценок «хорошо» и «отлично» на госэкзамене, доля защит на «отлично»"),
    ("Востребованность выпускников",
     "Запросите в центре карьеры или деканате сводку трудоустройства. Договоры с работодателями проверьте у ответственного за практику.",
     "Доля выпускников с гарантированным трудоустройством и перечень предприятий"),
    ("Профориентационная деятельность",
     "Возьмите план и итоговый отчёт ответственного за профориентацию. Опишите состоявшиеся мероприятия, аудиторию и участие студентов.",
     "Какие форматы провели, для кого и с каким результатом"),
    ("По профориентации",
     "Из журнала посещений, регистрационных листов и отчётов организаторов составьте таблицу. На каждое мероприятие отведите одну строку.",
     "Дата, школа или организация, мероприятие, число участников"),
    ("Работа со студентами",
     "Соберите отчёты кураторов и записи о встречах групп. Сгруппируйте работу по триместрам и месяцам, укажите даты и результаты.",
     "Триместр, месяц, встречи, консультации и мероприятия"),
]
SUB = {
    "4.1": "Методические семинары кафедры", "4.2": "Посещение занятий",
    "4.3": "Методические пособия и учебники, выпущенные преподавателями кафедры",
    "6.1": "Участие в научно-практических конференциях и семинарах",
    "6.2": "Участие в методических мероприятиях за исключением семинаров кафедры",
    "6.3": "Публикации студентов и совместные публикации со студентами",
}
HEADERS = {
    "1": ["Должность", "Категория", "Значение"], "2": ["ФИО", "Стажировка", "Сроки"],
    "3": ["ФИО", "Программа", "Сроки", "Объём / вид"],
    "4.1": ["Тема семинара", "Докладчик / организатор", "Дата"],
    "4.2": ["Триместр", "ФИО", "Должность", "Дисциплина", "Выводы"],
    "5": ["Организатор", "Конференция", "Дата"],
    "6.1": ["ФИО преподавателя", "Название конференции", "Место проведения", "Сроки проведения"],
    "6.2": ["ФИО", "Мероприятие", "Дата"], "6.3": ["Авторы", "Публикация"],
    "7": ["Направление", "Госэкзамен", "Защита"],
}


def blocks(records, site, start, end, draft):
    groups = {k: [] for k in [*SUB, *map(str, range(1, 12))]}
    staff = {}
    seen = set()
    for item in [*records, *site]:
        if item["id"] in seen or item["start"] > end or item["end"] < start:
            continue
        if item["part"] == "3" and item["precision"] == "day" and item["end"] > end:
            continue
        seen.add(item["id"])
        if item["position"]:
            staff[item["cells"][0]] = item["position"]
        warning = item["pending"]
        if item["precision"] == "sheet":
            warning += " Год взят с листа Excel."
        elif item["precision"] in ("year", "month") and (item["start"] < start or item["end"] > end):
            warning += " Уточните дату в пределах периода."
        key = item["id"]
        groups[item["part"]].append(dict(item, warning=warning.strip(),
            display_year=item["start"][:4] if item["precision"] in ("year", "sheet") else "",
            checked=draft.get("selection", {}).get(key, not warning),
            code=draft.get("codes", {}).get(key, item["code"])))
    sections = []
    for number, (title, guide, placeholder) in enumerate(SECTIONS, 1):
        key = str(number)
        parts = [dict(key=k, title=SUB.get(k, ""), rows=rows,
                      note=draft.get("subnotes", {}).get(k, ""),
                      extra=draft.get("extras", {}).get(k),
                      count=sum(r["checked"] for r in rows))
                 for k, rows in groups.items() if k.split(".")[0]==key and (k in SUB or number not in (4, 6))]
        sections.append(dict(number=number, title=title, guide=guide, placeholder=placeholder,
            parts=parts, text=draft.get("notes", {}).get(key, ""), extra=draft.get("extras", {}).get(key),
            has_sub=number in (4, 6), target=draft.get("targets", {}).get(key, key),
            staff=sorted(staff.items()) if number==1 else [],
            positions=Counter(staff.values()).items() if number==1 else []))
    return sections


def paragraph(doc, text, *, bold=False, center=False):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
    pf = p.paragraph_format
    pf.keep_with_next = bold
    pf.space_before = Pt(7 if bold else 1)
    pf.space_after = Pt(5)
    pf.line_spacing = 1.05
    run = p.add_run(text)
    run.bold, run.font.name, run.font.size = bold, "Times New Roman", Pt(11)
    return p


def table(doc, headers, rows, widths=None, matrix=False):
    t = doc.add_table(rows=0, cols=len(headers))
    t.autofit = False
    widths = widths or [1]*len(headers)
    for col, width in zip(t.columns, widths):
        col.width = Cm(17.4 * width / sum(widths))
    borders = OxmlElement("w:tblBorders")
    for tag in ("top","left","bottom","right","insideH","insideV"):
        edge = OxmlElement("w:"+tag)
        edge.set(qn("w:val"), "single")
        edge.set(qn("w:sz"), "5")
        borders.append(edge)
    t._tbl.tblPr.append(borders)
    for i, values in enumerate([headers, *rows]):
        row = t.add_row()
        pr = row._tr.get_or_add_trPr()
        if i==0:
            pr.append(OxmlElement("w:tblHeader"))
        if max(map(len, values))<1100:
            pr.append(OxmlElement("w:cantSplit"))
        for j, (cell, value) in enumerate(zip(row.cells, values)):
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if i==0 or (matrix and j!=1) else WD_ALIGN_PARAGRAPH.LEFT
            pf = p.paragraph_format
            pf.space_after = pf.space_before = Pt(2)
            pf.keep_with_next = i==0
            pf.line_spacing = 1
            if matrix and i==0 and j>=2:
                direction = OxmlElement("w:textDirection")
                direction.set(qn("w:val"), "btLr")
                cell._tc.get_or_add_tcPr().append(direction)
                row.height = Cm(1.45)
            run = p.add_run(value)
            run.font.name = "Times New Roman"
            run.bold = i==0
            run.font.size = Pt(8 if matrix else 10)


def trainings(doc, rows):
    matrix, other = {}, []
    for r in rows:
        name = r["cells"][0]
        if not r["code"]:
            other.append(r["cells"])
            continue
        key = re.sub(r"^(\S+)\s+([А-ЯЁ])[а-яё]+\s+([А-ЯЁ])[а-яё]+$",r"\1 \2. \3.",name)
        person = matrix.setdefault(key, {})
        person[r["code"]] = max(person.get(r["code"], ""), r["end"][:4])
    if matrix:
        paragraph(doc, "Год последнего повышения квалификации за выбранный период", bold=True)
        table(doc, ["№", "ФИО", *CODES],
              [[str(i), name, *(info.get(c, "") for c in CODES)] for i,(name,info) in enumerate(sorted(matrix.items()),1)],
              [.7,3.6]+[1]*len(CODES), True)
        paragraph(doc, ". ".join(f"{k} — {v.lower()}" for k,v in CODES.items())+".")
    if other:
        paragraph(doc, "Другие программы повышения квалификации", bold=True)
        table(doc, HEADERS["3"], other, [3,8,2,2])


def export(sections, start, end):
    doc = Document(settings.BASE_DIR/"data"/"umr.docx")
    def fmt(s):
        return date.fromisoformat(s).strftime("%d.%m.%Y")
    p = doc.paragraphs[3]
    run = p.add_run(f"за период с {fmt(start)} по {fmt(end)}")
    run.bold = True
    run.font.name, run.font.size = "Times New Roman", Pt(12)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for section in sections:
        number = section["number"]
        paragraph(doc, f"{number}. {section['title']}", bold=True)
        for part in section["parts"]:
            key = part["key"]
            if part["title"]:
                paragraph(doc, f"{key}. {part['title']}", bold=True)
            selected = [r for r in part["rows"] if r["checked"]]
            if not selected:
                if number == 2 and not (section["text"] or section["extra"] or part["rows"]):
                    paragraph(doc, "Нет")
                elif not (part["note"] or part["extra"] or (not part["title"] and section["text"])):
                    paragraph(doc, "")
            elif key=="3":
                trainings(doc, selected)
            elif key=="4.3":
                for i,r in enumerate(selected, 1):
                    name, work = r["cells"]
                    prefix = "" if name.split()[0].strip(",").lower() in work.lower() else name+". "
                    paragraph(doc, f"{i}. {prefix}{work}")
            else:
                if key=="2":
                    paragraph(doc, f"Направлено на стажировку для преподавания — {len(set(r['cells'][0] for r in selected))} чел.")
                widths = {"6.1":[3,7,4,3], "6.3":[4,13], "6.2":[4,9,3], "4.1":[8,5,3]}.get(key)
                table(doc, HEADERS[key], [r["cells"] for r in selected], widths)
            if part["title"]:
                for line in part["note"].splitlines():
                    paragraph(doc, line)
                if part["extra"]:
                    grid = part["extra"]["table"]
                    table(doc, grid[0], grid[1:])
        if section["has_sub"] and (section["text"] or section["extra"]):
            paragraph(doc, f"Дополнения к разделу {number}", bold=True)
        for line in section["text"].splitlines():
            paragraph(doc, line)
        if section["extra"]:
            grid = section["extra"]["table"]
            table(doc, grid[0], grid[1:])
    paragraph(doc, "Зав. кафедрой информационных систем\nи математических методов в экономике    ______________    __________________")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
