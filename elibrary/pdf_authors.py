"""Conservative author suggestions from the first PDF page, never an author selection.

Only page 1 is passed to pdfplumber's layout interpreter. PDF metadata authors and
names inside numbered bibliographies are deliberately not identity evidence.
"""
from io import BytesIO
import re
import unicodedata


class PdfAuthorError(ValueError):
    """An uploaded PDF cannot be safely inspected."""


_WORD = r"[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё]+(?:-[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё]+)?"
_FULL_WORD = r"[A-ZА-ЯЁ][a-zа-яё]+(?:-[A-ZА-ЯЁ][a-zа-яё]+)?"
_FULL = re.compile(rf"(?<![\w-])({_FULL_WORD})\s+({_FULL_WORD})\s+({_FULL_WORD})(?![\w-])")
_INITIALS_FIRST = re.compile(rf"(?<!\w)((?:[A-ZА-ЯЁ]\.\s*){{1,2}})\s*({_WORD})(?!\w)")
_SURNAME_FIRST = re.compile(rf"(?<!\w)({_WORD})\s*,?\s*((?:[A-ZА-ЯЁ]\.\s*){{1,2}})(?!\w)")
_NOT_NAMES = re.compile(r"университет|кафедр|факультет|федераци|государствен|националь|university|department|faculty|candidate|professor|research|science|student|associate|physical|mathematical|commons|copyright|journal|state|russia|\bperm\b", re.I)
_TRANSLIT = dict(zip("абвгдеёзийклмнопрстуфхцчшщъыьэюя", ("a","b","v","g","d","e","e","z","i","i","k","l","m","n","o","p","r","s","t","u","f","kh","ts","ch","sh","shch","","y","","e","yu","ya")))
_TRANSLIT.update({"ж": "zh"})


def _normal(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(text)).casefold().replace("ё", "е")).strip()


def _latin(text, scheme=0):
    value = "".join(_TRANSLIT.get(c, c) for c in _normal(text))
    if scheme == 1:
        value = value.replace("yu", "iu").replace("ya", "ia").replace("kh", "h")
    if scheme == 2:
        value = value.replace("yu", "u").replace("ya", "ja").replace("ts", "c")
    return value


def _forms(text):
    return {_normal(text), *(_latin(text, s) for s in range(3))}


def _name_parts(name, full=False):
    words = re.findall(r"[A-Za-zА-Яа-яЁё-]+", name)
    if full and len(words) == 3:
        return words[0], "".join(w[0] for w in words[1:]), words
    if not words:
        return "", "", []
    family = next((w for w in words if len(w) > 1), words[0])
    initials = "".join(w for w in words if len(w) == 1)
    return family, initials, words


def _mentions(text):
    """Require a byline-like line rather than arbitrary name occurrences in prose."""
    text = unicodedata.normalize("NFKC", text).strip()
    if re.match(r"^\s*\d+\s*[.)]", text) or re.search(r"\s/\s|//", text) or "©" in text or re.search(r"для цитирования|библиографическ|поступил|получен|\bDOI\b|– Текст", text, re.I):
        return []
    found = []
    for pattern, reverse in ((_INITIALS_FIRST, False), (_SURNAME_FIRST, True)):
        for match in pattern.finditer(text):
            initials, family = (match.group(2), match.group(1)) if reverse else match.groups()
            if not found and text[:match.start()].strip(" ,;•*†0123456789"):
                continue
            found.append({"name": f"{family.title()} {re.sub(r'\s+', '', initials)}", "full": False})
    if found:
        return list({m["name"]: m for m in found}.values())
    if _NOT_NAMES.search(text) or len(text.split()) > 5:
        return []
    match = _FULL.fullmatch(text.strip(" ,;*†0123456789"))
    return [{"name": " ".join(match.groups()), "full": True}] if match else []


def _match_roster(mention, roster):
    name = mention["name"]
    family, initials, words = _name_parts(name, mention["full"])
    matches = []
    for entry in roster:
        record_name = str(entry.get("name", "")).strip()
        rwords = re.findall(r"[A-Za-zА-Яа-яЁё-]+", record_name)
        if len(rwords) < 2:
            continue
        matched, translit = False, False
        if mention["full"] and len(rwords) == 3:
            # Both surname-first and given-name/patronymic/surname layouts occur.
            matched = sorted(_normal(w) for w in words) == sorted(_normal(w) for w in rwords)
            if not matched:
                matched = any(sorted(_latin(w, a) for w in words) == sorted(_latin(w, b) for w in rwords) for a in range(3) for b in range(3))
                translit = matched
        else:
            rinitials = "".join(w[0] for w in rwords[1:])
            family_matches = bool(_forms(family) & _forms(rwords[0]))
            initial_matches = bool(_forms(initials) & _forms(rinitials))
            # The transliterated initial of Ю is Y/I/U depending on convention.
            if not initial_matches:
                initial_matches = any("".join(_latin(w, s)[0] for w in rwords[1:]) == _normal(initials) for s in range(3))
            matched = family_matches and initial_matches
            translit = matched and _normal(family) != _normal(rwords[0])
        if matched:
            raw_id = entry.get("id", entry.get("author_id"))
            author_id = str(raw_id).strip() if raw_id is not None else None
            if author_id in ("", "-", "None"):
                author_id = None
            matches.append((record_name, author_id, translit))
    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        record_name, aid, translit = unique[0]
        reason = "транслитерация" if translit else ("полное ФИО" if mention["full"] else "фамилия и инициалы")
        return {"name": record_name, "author_id": aid, "confidence": "high" if mention["full"] and not translit else "medium", "evidence": f"Совпадение со списком кафедры: {reason}."}
    if len(unique) > 1:
        return {"name": name, "author_id": None, "confidence": "ambiguous", "evidence": "Несколько сотрудников имеют совпадающие ФИО/инициалы; выбор требуется вручную."}
    return {"name": name, "author_id": None, "confidence": "low", "evidence": "Имя обнаружено в авторской строке; однозначного совпадения со списком кафедры нет."}


def _title(lines, cutoff, author_lines):
    candidates = []
    for i, line in enumerate(lines):
        text = line["text"].strip()
        if i in author_lines or line["top"] >= cutoff or len(re.findall(r"[A-Za-zА-Яа-яЁё]+", text)) < 2:
            continue
        if re.search(r"^(?:УДК|UDC|JEL|ISSN|DOI|EDN)|https?://|аннотац|abstract|университет|university|факультет|faculty|department|кафедр|библиограф|//|^\d+\.", text, re.I):
            continue
        if re.search(r"кандидат|бакалавр|candidate|student|^Пермь|^State University|^О СТАТЬЕ", text, re.I):
            continue
        chars = line.get("chars", [])
        size = max((c.get("size", 0) for c in chars), default=0)
        bold = any(re.search(r"bold|bx|bd", c.get("fontname", ""), re.I) for c in chars)
        candidates.append((i, size, bold, text))
    if not candidates:
        return ""
    largest = max(c[1] for c in candidates)
    eligible = [c for c in candidates if c[1] >= largest - .6]
    if any(c[2] for c in eligible):
        eligible = [c for c in eligible if c[2]]
    if any(re.search(r"[А-Яа-яЁё]", c[3]) for c in eligible):
        eligible = [c for c in eligible if re.search(r"[А-Яа-яЁё]", c[3])]
    anchor = eligible[0]
    selected = [anchor]
    for line in eligible[1:]:
        if line[0] <= selected[-1][0] + 1:
            selected.append(line)
        else:
            break
    return re.sub(r"\s+\d+$", "", " ".join(c[3] for c in selected)).strip()


def extract_pdf_authors(data, roster=None):
    """Return suggestions from page one. Raise PdfAuthorError on invalid/encrypted PDFs."""
    if not isinstance(data, (bytes, bytearray)) or not data or len(data) > 50 * 1024 * 1024:
        raise PdfAuthorError("Ожидается непустой PDF размером не более 50 МБ.")
    if b"%PDF-" not in data[:1024]:
        raise PdfAuthorError("Файл не содержит заголовка PDF.")
    try:
        import pdfplumber
    except ImportError as exc:
        raise PdfAuthorError("Для чтения PDF установите pdfplumber из зависимостей проекта.") from exc
    try:
        with pdfplumber.open(BytesIO(data), pages=[1]) as document:
            if not document.pages:
                raise PdfAuthorError("PDF не содержит первой страницы.")
            page = document.pages[0]
            text = page.extract_text() or ""
            lines = page.extract_text_lines()
            height = page.height
    except PdfAuthorError:
        raise
    except Exception as exc:
        raise PdfAuthorError("Не удалось прочитать первую страницу PDF: файл повреждён или защищён паролем.") from exc
    # CID placeholders and mostly non-alphabetic extraction are not usable text.
    stripped = re.sub(r"\(cid:\d+\)", "", text)
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", stripped)
    needs_ocr = len(letters) < 20 or len(stripped) < len(text) * .5
    warnings = ["Обработана только первая страница. Найденные авторы требуют подтверждения; первый кандидат автоматически не выбирается."]
    if needs_ocr:
        warnings.append("Первая страница является сканом или имеет нечитаемый текстовый слой; требуется OCR первой страницы либо ручной ввод автора.")
        return {"title": "", "doi": "", "edn": "", "candidates": [], "warnings": warnings, "text_excerpt": "", "needs_ocr": True}
    cutoff = min((l["top"] for l in lines if re.search(r"аннотац|abstract", l["text"], re.I)), default=height)
    mentions, author_lines = [], set()
    for i, line in enumerate(lines):
        if line["top"] >= cutoff:
            continue
        for mention in _mentions(line["text"]):
            mentions.append((mention, i))
            author_lines.add(i)
    candidates, seen = [], set()
    for mention, i in mentions:
        candidate = _match_roster(mention, roster or [])
        family, initials, _ = _name_parts(candidate["name"], len(re.findall(r"[A-Za-zА-Яа-яЁё-]+", candidate["name"])) == 3)
        key = (candidate["author_id"] or _latin(family), _latin(initials))
        if key in seen:
            continue
        seen.add(key)
        candidate["evidence"] = f"Первая страница: {lines[i]['text'][:180]} — {candidate['evidence']}"
        candidates.append(candidate)
    if not candidates:
        warnings.append("Надёжная авторская строка на первой странице не найдена; укажите автора вручную.")
    if len(candidates) > 1:
        warnings.append("На первой странице несколько авторов. Выберите проверяемого автора явно.")
    if any(c["confidence"] == "ambiguous" for c in candidates):
        warnings.append("В списке кафедры есть неоднозначное совпадение; AuthorID не назначен.")
    doi = re.search(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", text, re.I)
    edn = re.search(r"\bEDN\s*[:：]?\s*([A-Z]{6})\b", text, re.I)
    return {"title": _title(lines, cutoff, author_lines), "doi": doi.group(0).rstrip(".,;)") if doi else "", "edn": edn.group(1).upper() if edn else "", "candidates": candidates, "warnings": warnings, "text_excerpt": text[:6000], "needs_ocr": False}


def extract_authors_from_text(text, roster=None):
    """Suggest authors from caller-supplied FIRST-PAGE OCR text, without geometry.

    OCR names and identifiers are suggestions only. The caller must restrict the
    supplied text to the first page and tell the user OCR may contain errors.
    """
    if not isinstance(text, str):
        raise PdfAuthorError("Ожидается текст первой страницы.")
    text = text[:100000]
    lines = [{"text": line.strip(), "top": i, "chars": []} for i, line in enumerate(text.splitlines()) if line.strip()]
    cutoff = min((l["top"] for l in lines if re.search(r"аннотац|abstract", l["text"], re.I)), default=100000)
    mentions, author_lines = [], set()
    for i, line in enumerate(lines):
        if line["top"] >= cutoff:
            continue
        for mention in _mentions(line["text"]):
            mentions.append((mention, i))
            author_lines.add(i)
    candidates, seen = [], set()
    for mention, i in mentions:
        candidate = _match_roster(mention, roster or [])
        family, initials, _ = _name_parts(candidate["name"], len(re.findall(r"[A-Za-zА-Яа-яЁё-]+", candidate["name"])) == 3)
        key = (candidate["author_id"] or _latin(family), _latin(initials))
        if key in seen:
            continue
        seen.add(key)
        if candidate["confidence"] == "high":
            candidate["confidence"] = "medium"
        candidate["evidence"] = f"Текст/OCR первой страницы: {lines[i]['text'][:180]} — {candidate['evidence']}"
        candidates.append(candidate)
    warnings = ["Использован текст первой страницы без геометрии; OCR может ошибаться. Кандидаты и идентификаторы требуют подтверждения, автоматического выбора нет."]
    if len(candidates) > 1:
        warnings.append("Найдено несколько авторов: выберите проверяемого автора явно.")
    if not candidates:
        warnings.append("Авторская строка не распознана; требуется ручной ввод автора.")
    # A DOI may wrap after a hyphen, but never replace OCR letters by digits.
    doi_text = re.sub(r"(?<=-)\s*\n\s*(?=\d)", "", text)
    doi = ""
    for match in re.finditer(r"\b10\.\d{4,9}/\S+", doi_text, re.I):
        value = match.group(0).rstrip(".,;)")
        if re.fullmatch(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", value):
            doi = value
            break
    edn = re.search(r"\bEDN\s*[:：]?\s*([A-Z]{6})\b", text, re.I)
    return {"title": _title(lines, cutoff, author_lines), "doi": doi, "edn": edn.group(1).upper() if edn else "", "candidates": candidates, "warnings": warnings, "text_excerpt": text[:6000], "needs_ocr": len(re.findall(r"[A-Za-zА-Яа-яЁё]", text)) < 20}
