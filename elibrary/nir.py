"""Compile the NIR report from saved checks and confirmed Excel imports."""
from collections import defaultdict
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from urllib.parse import parse_qs, urlparse
from zipfile import ZipFile

from django.conf import settings
from django.utils import timezone
from docx import Document
from docx.oxml import OxmlElement
from docx.shared import Pt

from .categories import NIR_CATEGORIES, PUBLICATIONS, result_category
from .doi import doi_url, normalize_doi, text_key
from .excel_import import name_key, split_people
from .models import AuthorCache, NirDoiMatch, NirEntry, NirStudent, Teacher


def initials_key(key):
    words = key.split()
    if len(words) >= 3:
        return words[0], "".join(word[0] for word in words[1:])
    if len(words) == 2 and len(words[1]) <= 2:
        return tuple(words)
    return None


class Participants:
    def __init__(self, teachers, students):
        self.full = defaultdict(set)
        self.initials = defaultdict(set)
        for kind, names in [('teacher', teachers), ('student', students)]:
            for name in names:
                match = kind, name
                key = name_key(name)
                self.full[key].add(match)
                if initials_key(key):
                    self.initials[initials_key(key)].add(match)

    def match(self, name):
        key = name_key(name)
        choices = self.full.get(key, set())
        if not choices and len(key.split()) >= 2 and all(len(part) <= 2 for part in key.split()[1:]):
            choices = self.initials.get(initials_key(key), set())
        return next(iter(choices)) if len(choices) == 1 else ("unknown", name)


def saved_publications(owner, year, selected_ids, people):
    snapshots = AuthorCache.objects.filter(
        owner=owner, teacher_id__in=selected_ids,
        start_year__lte=year, end_year__gte=year, cached_at__isnull=False,
    ).select_related("teacher", "latest_job").order_by("-cached_at", "-pk")
    seen = set()
    merged = {}
    excluded = 0
    incomplete = 0
    for snapshot in snapshots:
        if snapshot.latest_job and snapshot.latest_job.parameters.get("source_mode") == "demo":
            continue
        if snapshot.teacher_id in seen:
            continue
        seen.add(snapshot.teacher_id)
        if not snapshot.source_complete or not snapshot.latest_job or snapshot.latest_job.parameters.get("publication_scope") != "all":
            incomplete += 1
        for row in snapshot.results:
            if row.get("year") != year or row.get("origin_mode") == "demo":
                continue
            if row.get("status") != "confirmed":
                excluded += 1
                continue
            card = snapshot.articles.get(str(row["id"]), {})
            names = [a.get("full_name") or a.get("name") for a in card.get("authors", [])]
            names = [name for name in names if name] or split_people(str(row.get("authors") or ""))
            names.append(snapshot.teacher.name)
            title = row["title"]
            record = merged.setdefault(str(row["id"]), {
                "category": result_category(row), "title": title,
                "description": row.get("bibliography") or row.get("journal", ""),
                "source_url": row.get("url", ""), "people": [], "record_id": None,
                "role": "", "degree": "", "aspirant": "", "source": "eLibrary",
                "elibrary_id": str(row["id"]), "doi": "", "doi_source": "",
            })
            if not record["doi"]:
                record["doi"] = normalize_doi(card.get("doi")) or normalize_doi(row.get("doi"))
                if record["doi"]:
                    record["doi_source"] = "eLibrary"
            matches = [people.match(name) for name in names[:-1]]
            matches.append(("teacher", snapshot.teacher.name))
            record["people"] = list(dict.fromkeys(record["people"] + matches))
    return list(merged.values()), len(seen), excluded, incomplete


def publication_id(url):
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.hostname in {"www.elibrary.ru", "elibrary.ru"} and parsed.path == "/item.asp":
        return parse_qs(parsed.query).get("id", [None])[0]
    return None


def add_doi_details(owner, year, rows):
    work_keys = []
    for row in rows:
        row["doi_applicable"] = row["category"] in PUBLICATIONS or bool(row["doi"])
        row["doi_key"] = ""
        row["doi_searched"] = False
        if row["category"] in PUBLICATIONS and not row["doi"] and row["people"]:
            if row.get("elibrary_id"):
                identity = "elibrary:" + row["elibrary_id"]
            else:
                identity = f"excel:{row['record_id']}:" + ",".join(row["imported_people"])
            value = f"{identity}|{year}|{row['category']}|{text_key(row['title'])}"
            row["doi_key"] = sha256(value.encode("utf-8")).hexdigest()
            work_keys.append(row["doi_key"])
    matches = {}
    keys = list(dict.fromkeys(work_keys))
    for start in range(0, len(keys), 500):
        matches.update({match.work_key: match for match in
                        NirDoiMatch.objects.filter(owner=owner, work_key__in=keys[start:start + 500])})
    recent = timezone.now() - timedelta(hours=24)
    for row in rows:
        if match := matches.get(row["doi_key"]):
            row["doi"] = match.doi
            row["doi_source"] = match.source
            row["doi_searched"] = bool(match.doi or match.checked_at >= recent)
        row["doi_url"] = doi_url(row["doi"]) if row["doi"] else ""


def report_data(owner, year, author_id=""):
    teachers = list(Teacher.objects.order_by("name"))
    selected = [teacher for teacher in teachers if not author_id or teacher.pk == author_id]
    students = list(NirStudent.objects.filter(owner=owner, year=year).order_by("name").values_list("name", flat=True))
    people = Participants([teacher.name for teacher in teachers], students)
    selected_names = {teacher.name for teacher in selected}
    rows, scanned, excluded, incomplete = saved_publications(owner, year, [t.pk for t in selected], people)
    source_by_id = {publication_id(r["source_url"]): r for r in rows if publication_id(r["source_url"])}
    for item in NirEntry.objects.filter(owner=owner, year=year).order_by("title", "pk"):
        matches = list(dict.fromkeys(people.match(name) for name in item.participants))
        if author_id and not any(kind == "teacher" and name in selected_names for kind, name in matches):
            continue
        fields = ("category", "title", "description", "source_url", "role", "degree", "aspirant")
        row = {field: getattr(item, field) for field in fields}
        doi = normalize_doi(item.doi) or normalize_doi(item.source_url)
        row.update(record_id=item.pk, people=matches, source="Excel",
                   doi=doi, doi_source="Excel" if doi else "", imported_people=item.participants)
        item_id = publication_id(item.source_url) if item.category in PUBLICATIONS else None
        row["elibrary_id"] = item_id
        existing = source_by_id.get(item_id)
        if existing:
            row["people"] = list(dict.fromkeys(existing["people"] + matches))
            row["description"] = item.description or existing["description"]
            if not row["doi"]:
                row["doi"], row["doi_source"] = existing["doi"], existing["doi_source"]
            rows.remove(existing)
        rows.append(row)
        if item_id:
            source_by_id[item_id] = row
    rows.sort(key=lambda r: (list(NIR_CATEGORIES).index(r["category"]), r["title"].casefold()))
    add_doi_details(owner, year, rows)
    for row in rows:
        row["category_label"] = NIR_CATEGORIES[row["category"]]
        row["students"] = [name for kind, name in row["people"] if kind == "student"]
        row["teachers"] = [name for kind, name in row["people"] if kind == "teacher"]
        row["unmatched"] = [name for kind, name in row["people"] if kind == "unknown"]
    matched = {name for row in rows for name in row["students"]}
    return {
        "year": year, "teachers": teachers, "selected": selected, "rows": rows,
        "students": [name for name in students if not author_id or name in matched],
        "student_count": len(students), "scanned": scanned, "excluded": excluded, "incomplete": incomplete,
        "doi_pending": sum(bool(row["doi_key"] and not row["doi_searched"]) for row in rows),
    }


def write_paragraph(paragraph, text):
    if paragraph.runs:
        paragraph.runs[0].text = text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(text)


def replace_rows(table, start, sample, data, empty):
    template = deepcopy(table.rows[sample]._tr)
    for row in table.rows[start:]:
        table._tbl.remove(row._tr)
    for values in data or [empty]:
        row = deepcopy(template)
        if sum(len(value) for value in values) < 950:
            row.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        table._tbl.append(row)
        for cell, value in zip(table.rows[-1].cells, values):
            first, *rest = cell.paragraphs
            write_paragraph(first, value)
            for paragraph in rest:
                paragraph._p.getparent().remove(paragraph._p)


def record_text(row):
    names = list(dict.fromkeys(name for _, name in row["people"]))
    lines = [row["category_label"], row["title"]]
    if names:
        lines.append("Авторы или участники: " + ", ".join(names))
    if row["role"]:
        lines.append("Роль: " + row["role"])
    if row.get("doi_applicable", row["category"] in PUBLICATIONS):
        lines.append("DOI: " + (row.get("doi") or "нету"))
    lines.extend(value for value in (row["description"], row["source_url"]) if value)
    return "\n".join(lines)


def numbered(rows):
    return [(f"{i}.", record_text(row)) for i, row in enumerate(rows, 1)]


def make_nir_docx(data):
    template = settings.BASE_DIR / "data" / "nir.docx"
    document = Document(template)
    for index, paragraph in enumerate(document.paragraphs):
        for run in paragraph.runs:
            if "{{ year }}" in run.text:
                run.text = run.text.replace("{{ year }}", str(data["year"]))
        if index in {10, 11, 12, 13, 14, 16, 18, 20, 24}:
            paragraph.paragraph_format.keep_with_next = True
    if data.get("introduction"):
        anchor = document.paragraphs[10]
        heading = anchor.insert_paragraph_before("Введение", style=anchor.style)
        heading.alignment = anchor.alignment
        heading.runs[0].bold = True
        heading.paragraph_format.keep_with_next = True
        introduction = anchor.insert_paragraph_before("\n".join(data["introduction"]), style=anchor.style)
        introduction.paragraph_format.keep_together = True
        introduction.paragraph_format.space_after = Pt(14)
    rows = data["rows"]
    works = [row for row in rows if row["category"] not in {"event", "defense"} and (row["teachers"] or not row["students"])]
    events = [row for row in rows if row["category"] == "event"]
    student_works = [row for row in rows if row["students"] and row["category"] not in {"event", "defense"}]
    defenses = [(name, row["role"], row["degree"], row["aspirant"])
                for row in rows if row["category"] == "defense"
                for name in row["teachers"] + row["unmatched"] + row["students"]]
    staff = [(f"{i}.", teacher.name, teacher.department)
             for i, teacher in enumerate(data["selected"], 1)]
    replace_rows(document.tables[0], 0, 0, staff, ("", "Нет данных", ""))
    replace_rows(document.tables[1], 0, 1, numbered(works), ("", "Нет данных"))
    replace_rows(document.tables[2], 0, 1, numbered(events), ("", "Нет данных"))
    replace_rows(document.tables[3], 0, 1, [(f"{i}.", name) for i, name in enumerate(data["students"], 1)], ("", "Нет данных"))
    replace_rows(document.tables[4], 0, 1, numbered(student_works), ("", "Нет данных"))
    replace_rows(document.tables[5], 1, 2, [(f"{i}.", *fields) for i, fields in enumerate(defenses, 1)], ("", "Нет данных", "", "", ""))
    # Preserve the university template's package, styles and header as supplied.
    rendered = BytesIO()
    document.save(rendered)
    output = BytesIO()
    with ZipFile(template) as old, ZipFile(rendered) as new, ZipFile(output, "w") as final:
        for part in old.infolist():
            source = new if part.filename == "word/document.xml" else old
            final.writestr(part, source.read(part.filename))
    return output.getvalue()
