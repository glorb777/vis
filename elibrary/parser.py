"""Parse supplied eLibrary HTML without fetching or retaining personal sidebars."""
import re
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag
from .categories import publication_type as classify_type
from .doi import normalize_doi


class ParserError(ValueError):
    """The input is an access page or does not contain the expected structure."""


def _text(node):
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip() if node else ""


def _id(url, key="id"):
    return parse_qs(urlparse(url or "").query).get(key, [None])[0]


def _soup(html):
    soup = BeautifulSoup(html, "html.parser")
    title = _text(soup.title).casefold()
    blocked = ("доступ ограничен", "доступ запрещен", "доступ запрещён", "access denied", "captcha", "проверка безопасности")
    if any(word in title for word in blocked) or soup.select_one('input[name="captcha"], img[src*="captcha"]'):
        raise ParserError("Страница требует проверки доступа или CAPTCHA; публикации не обработаны.")
    return soup


def parse_author_list(html):
    """Parse author-list and query-result rows; reference IDs are not item IDs."""
    soup = _soup(html)
    rows = soup.find_all("tr", id=re.compile(r"^(?:arw|brw|a)\d+$"))
    text = _text(soup)
    total_match = re.search(r"(?:Всего\s+найдено|Найдено(?:\s+публикаций)?)\s*:?\s*(\d+)", text, re.I)
    total = int(total_match.group(1)) if total_match else None
    if not rows and total != 0:
        raise ParserError("Не обнаружена таблица публикаций: проверьте тип страницы и доступ к источнику.")
    author_input = soup.find("input", attrs={"name": "authorid"})
    author_id = author_input.get("value") or None if author_input else None
    title = _text(soup.title)
    author_name = re.split(r"\s*[-–—]\s*Список публикаций", title, flags=re.I)[0] if "список публикаций" in title.casefold() else ""
    page_input = soup.find("input", attrs={"name": "pagenum"})
    page = int(page_input.get("value", "1")) if page_input and str(page_input.get("value", "1")).isdigit() else 1
    pages = []
    for link in soup.find_all("a", href=True):
        match = re.search(r"goto_page\((\d+)\)", link["href"])
        if match:
            pages.append(int(match.group(1)))
        p = _id(link["href"], "pagenum")
        if p and p.isdigit():
            pages.append(int(p))
    items, seen = [], set()
    for row in rows:
        cells = row.find_all("td", recursive=False)
        if len(cells) < 2:
            continue
        cell = cells[1]
        reference = row["id"].startswith("brw")
        item_id = re.sub(r"\D", "", row["id"])
        key = (reference, item_id)
        if key in seen:
            continue
        seen.add(key)
        link = cell.find("a", href=re.compile(r"(?:^|/)item\.asp\?"))
        heading = link or cell.find("b")
        if heading is None:
            continue
        name = _text(heading)
        authors = _text(cell.find("i"))
        journal_link = cell.find("a", href=re.compile(r"contents\.asp\?"))
        detail = _text(cell)
        # Do not interpret dates or numbers occurring inside the title as publication years.
        if detail.startswith(name):
            detail = detail[len(name):].strip()
        if authors and detail.startswith(authors):
            detail = detail[len(authors):].strip()
        years = re.findall(r"\b(?:18|19|20|21)\d{2}\b", detail)
        # An issue number can be written without whitespace ("№2"). City/year alone
        # does not establish a book type; retain unknown instead of guessing.
        nonjournal = re.search(r"\b(?:в\s+книге|в\s+сборнике)\s*:|\bмонограф|\bсборник|\bматериалы\b.*\b(?:конференц|конгресс|симпозиум|форум|семинар)", detail, re.I)
        publication_type = "other" if nonjournal else ("journal_article" if journal_link and re.search(r"\bТ\.|№\s*\S|\bС\.\s*\d", detail) else "unknown")
        if nonjournal and re.search(r"конференц|конгресс|симпозиум|форум|семинар", detail, re.I):
            publication_type = "proceedings"
        elif nonjournal and not re.match(r"в книге", detail, re.I):
            publication_type = classify_type(detail)
        items.append({"id": item_id, "title": name, "year": int(years[0]) if years else None,
                      "url": "" if reference else f"https://elibrary.ru/item.asp?id={item_id}",
                      "authors": authors, "journal": _text(journal_link), "bibliography": detail,
                      "kind": "reference" if reference else "article", "publication_type": publication_type})
    warnings = []
    if any(i["kind"] == "reference" for i in items):
        warnings.append("Есть записи из библиографий: без карточки нельзя получить авторские аффилиации.")
    if author_id is None:
        warnings.append("Страница не подтверждает принадлежность записей выбранному AuthorID.")
    if total is None:
        warnings.append("Общее число публикаций не обнаружено; полнота списка не подтверждена.")
    return {"author_id": author_id, "author_name": author_name, "items": items,
            "total_records": total, "has_next": any(p > page for p in pages), "page": page,
            "warnings": warnings}


def _initial_key(name):
    words = re.findall(r"[^\W\d_]+", name.casefold().replace("ё", "е"), re.UNICODE)
    if not words:
        return "", ""
    return words[0], "".join(w[0] if len(w) > 1 else w for w in words[1:])


def _card_doi(soup, title_node):
    metadata_names = {"citation_doi", "doi", "dc.identifier.doi", "dc.identifier", "prism.doi"}
    for meta in soup.find_all("meta"):
        name = (meta.get("name") or meta.get("property") or "").casefold()
        if name in metadata_names and (doi := normalize_doi(meta.get("content"))):
            return doi
    # The DOI belongs to the card's citation header, before its abstract or references.
    end_of_citation = re.compile(
        r"^\s*(?:аннотация|ключевые слова|(?:список |цитируемая )?литератур[аы]|библиография|похожие публикации|abstract|references)\s*:?\s*$",
        re.IGNORECASE,
    )
    title_seen = False
    for node in soup.descendants:
        if node is title_node:
            title_seen = True
        if isinstance(node, NavigableString):
            if title_seen and end_of_citation.fullmatch(str(node)):
                break
            if re.match(r"^\s*doi\s*:", node, re.IGNORECASE):
                if doi := normalize_doi(node):
                    return doi
        if isinstance(node, Tag) and node.name == "a":
            label = _text(node)
            if re.match(r"^(?:doi\b|10\.|https?://(?:dx\.)?doi\.org/)", label, re.IGNORECASE):
                if doi := normalize_doi(node.get("href")):
                    return doi
    return ""


def parse_article(html):
    soup = _soup(html)
    canonical = soup.find("link", rel="canonical")
    item_id = _id(canonical.get("href")) if canonical else None
    if not item_id:
        form = soup.find("form", action=re.compile(r"item\.asp\?id="))
        item_id = _id(form.get("action")) if form else None
    title_node = soup.select_one("p.bigtext")
    if not item_id or not title_node:
        raise ParserError("Не обнаружена карточка статьи с идентификатором и заголовком.")
    warnings, authors, affiliations = [], [], []
    # Both saved and current pages have direct byline divs with span.help and
    # superscripts. New pages omit about_author.gif, so icons are not required.
    # Start after the article title to avoid sidebar and journal-help widgets.
    scope = None
    for cell in title_node.find_all_next("td"):
        if any(div.select_one("span.help") and div.find("sup") for div in cell.find_all("div", recursive=False)):
            scope = cell
            break
    if scope is None:
        icon = soup.find("img", src=re.compile(r"about_author\.(?:gif|png)"))
        scope = icon.find_parent("td") if icon else None
    if scope:
        author_containers = []
        for container in scope.find_all("div", recursive=False):
            span = container.select_one("span.help")
            name = _text(span)
            if not name:
                continue
            author_containers.append(container)
            indices = [n for sup in container.find_all("sup") for n in re.findall(r"\d+", _text(sup))]
            author_link = container.find("a", href=re.compile(r"author(?:_profile|_items)?\.asp\?"))
            aid = (_id(author_link.get("href"), "authorid") or _id(author_link.get("href"))) if author_link else None
            authors.append({"name": name, "full_name": "", "author_id": aid,
                            "affiliation_indices": list(dict.fromkeys(indices))})
        for span in scope.select("span.help1"):
            prev = span.find_previous("sup")
            if prev and span.find_parent("td") is scope and prev.find_parent("td") is scope and prev.find_parent("div") not in author_containers:
                idx = re.findall(r"\d+", _text(prev))
                if idx:
                    affiliations.append({"index": idx[0], "name": _text(span)})
    else:
        # Many non-journal cards list authors without numbered affiliations.
        # Citation metadata identifies names but never proves an affiliation.
        for node in soup.find_all("meta", attrs={"name": re.compile(r"^citation_author$", re.I)}):
            name = node.get("content", "").strip()
            if name:
                authors.append({"name": name, "full_name": "", "author_id": None,
                                "affiliation_indices": []})
    # A saved tooltip is evidence only for the matching unique author, never for every coauthor.
    for tooltip in soup.select("div.tooltip"):
        link = tooltip.find("a", href=re.compile(r"author_profile\.asp\?"))
        full_name = _text(tooltip.find("b"))
        if not link or not full_name:
            continue
        candidates = [a for a in authors if _initial_key(a["name"]) == _initial_key(full_name)]
        if len(candidates) == 1:
            aid = _id(link.get("href"), "authorid") or _id(link.get("href"))
            if candidates[0]["author_id"] in (None, aid):
                candidates[0].update(full_name=full_name, author_id=aid)
    year_match = re.search(r"\bГод\s*:\s*((?:18|19|20|21)\d{2})\b", _text(soup))
    if not year_match:
        year_meta = soup.find("meta", attrs={"name": re.compile(r"^(?:citation_publication_date|publication_date|dc\.date)$", re.I)})
        year_match = re.search(r"\b((?:18|19|20|21)\d{2})\b", year_meta.get("content", "")) if year_meta else None
    doi = _card_doi(soup, title_node)
    publication_type = "unknown"
    type_label = ""
    # Classify only the explicitly labelled item type, never journal mentions in
    # references, founders, or related-publication widgets.
    for label in soup.find_all(string=re.compile(r"^\s*Тип\s*:", re.I)):
        value_node = label.find_next_sibling()
        value = re.sub(r"^\s*Тип\s*:\s*", "", str(label), flags=re.I).strip()
        if not value and value_node is not None:
            value = _text(value_node)
        if value and not re.match(r"^(?:Язык|Год|Том|Выпуск)\s*:", value, re.I):
            type_label = value
            publication_type = classify_type(value)
            break
    if not authors:
        warnings.append("Авторы и их связи с организациями не извлечены.")
    if not affiliations:
        warnings.append("Аффилиации не извлечены; отсутствие сведений не означает отсутствие ПГНИУ.")
    return {"id": item_id, "title": _text(title_node), "year": int(year_match.group(1)) if year_match else None,
            "doi": doi, "authors": authors, "publication_type": publication_type, "type_label": type_label,
            "affiliations": affiliations, "warnings": warnings}
