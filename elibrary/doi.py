"""DOIs from publication metadata and public DOI registries."""

from html import unescape
import re
from unicodedata import normalize
from urllib.parse import quote, unquote, urlsplit

import httpx


CROSSREF_URL = "https://api.crossref.org/works"
DATACITE_URL = "https://api.datacite.org/dois"
DOI_RESOLVERS = {"doi.org", "dx.doi.org"}
DOI_FORMAT = re.compile(r"10\.[0-9]{4,9}(?:\.[0-9]+)*/\S+", re.IGNORECASE)


def normalize_doi(value):
    if not isinstance(value, str):
        return ""
    value = re.sub(r"^doi\s*:\s*", "", value.strip(), flags=re.IGNORECASE)
    if value.lower().startswith(("https://", "http://")):
        try:
            url = urlsplit(value)
            if url.hostname not in DOI_RESOLVERS or url.username is not None:
                return ""
            value = unquote(url.path.lstrip("/"))
        except ValueError:
            return ""
    if len(value) <= 500 and value.isprintable() and "\\" not in value and DOI_FORMAT.fullmatch(value):
        return value
    return ""


def doi_url(doi):
    return "https://doi.org/" + quote(doi, safe="/")


def text_key(text):
    if not isinstance(text, str):
        return ""
    text = unescape(re.sub(r"</?(?:jats:)?[a-zA-Z][^>]*>", "", text))
    text = normalize("NFKC", text).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", text))


class DoiRegistryError(ValueError):
    pass


def records(client, url, params, registry, path):
    try:
        response = client.get(url, params=params)
        response.raise_for_status()
        payload = response.json()
        for key in path:
            payload = payload[key]
        if not isinstance(payload, list):
            raise ValueError("Invalid registry response")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            raise DoiRegistryError(f"{registry} ограничил частоту запросов.") from exc
        raise DoiRegistryError(f"{registry} вернул ошибку HTTP {exc.response.status_code}.") from exc
    except (httpx.RequestError, KeyError, TypeError, ValueError) as exc:
        raise DoiRegistryError(f"Не удалось получить данные от {registry}.") from exc
    return payload


def surname_matches(name, family, given):
    name_parts = text_key(name).split()
    family_parts = text_key(family).split()
    if not family_parts:
        return False
    count = len(family_parts)
    given_parts = text_key(given).split()
    if name_parts[:count] == family_parts:
        other = name_parts[count:]
    elif name_parts[-count:] == family_parts:
        other = name_parts[:-count]
    else:
        return False
    if not other or not given_parts:
        return False
    local_first, registry_first = other[0], given_parts[0]
    if len(local_first) > 2 and len(registry_first) > 2:
        return local_first == registry_first
    return local_first[0] == registry_first[0]


def crossref_candidates(client, title, year, names, category):
    items = records(client, CROSSREF_URL, {
        "query.bibliographic": title,
        "filter": f"from-pub-date:{year},until-pub-date:{year}",
        "rows": 12,
        "select": "DOI,title,author,type,published,published-online,published-print,issued",
    }, "Crossref", ("message", "items"))
    expected_types = {
        "journal_article": {"journal-article"},
        "proceedings": {"proceedings-article"},
        "book": {"book", "monograph", "edited-book", "reference-book", "book-chapter"},
        "dissertation": {"dissertation"},
    }.get(category)
    wanted = text_key(title)
    for item in items:
        if not isinstance(item, dict) or (expected_types and item.get("type") not in expected_types):
            continue
        if not any(isinstance(value, str) and text_key(value) == wanted for value in item.get("title") or []):
            continue
        dates = [item.get(key) or {} for key in ("published", "published-online", "published-print", "issued")]
        if not any([year] == (part or [])[:1] for date in dates for part in date.get("date-parts", [])):
            continue
        if any(surname_matches(name, author.get("family") or "", author.get("given") or "")
               for author in item.get("author") or [] if isinstance(author, dict) for name in names):
            doi = normalize_doi(item.get("DOI"))
            if doi:
                yield doi


def datacite_candidates(client, title, year, names, category):
    # The title is a phrase in a specific metadata field, not a query typed by the user.
    phrase = title.replace("\\", "\\\\").replace('"', '\\"')
    items = records(client, DATACITE_URL, {
        "query": f'titles.title:"{phrase}" AND publicationYear:{year}',
        "page[size]": 12,
        "fields[dois]": "doi,titles,publicationYear,creators,types",
    }, "DataCite", ("data",))
    # Exclude related datasets, reviews and preprints from publication DOI matches.
    expected_types = {
        "journal_article": {"JournalArticle"},
        "proceedings": {"ConferencePaper"},
        "book": {"Book", "BookChapter"},
        "dissertation": {"Dissertation"},
    }.get(category)
    wanted = text_key(title)
    for item in items:
        if not isinstance(item, dict):
            continue
        work = item.get("attributes") or {}
        if str(work.get("publicationYear")) != str(year):
            continue
        resource_type = (work.get("types") or {}).get("resourceTypeGeneral")
        if expected_types and resource_type not in expected_types | {"Text"}:
            continue
        if resource_type in {"Dataset", "Preprint", "PeerReview", "Software"}:
            continue
        if not any(text_key(value.get("title") or "") == wanted
                   for value in work.get("titles") or [] if isinstance(value, dict)):
            continue
        if any(surname_matches(name, creator.get("familyName") or "", creator.get("givenName") or "")
               for creator in work.get("creators") or [] if isinstance(creator, dict) for name in names):
            doi = normalize_doi(work.get("doi") or item.get("id"))
            if doi:
                yield doi


def lookup_doi(client, title, year, names, category):
    """Accept a unique match only when title, year and an author agree."""
    for source, candidates in (("Crossref", crossref_candidates), ("DataCite", datacite_candidates)):
        matches = {doi.casefold(): doi for doi in candidates(client, title, year, names, category)}
        if len(matches) == 1:
            return next(iter(matches.values())), source
        if matches:
            # Registry evidence is ambiguous. A second catalog cannot resolve it.
            break
    return "", ""
