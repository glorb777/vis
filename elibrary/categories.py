import re


PUBLICATIONS = {
    "journal_article": "Статьи в журналах",
    "proceedings": "Материалы конференций",
    "book": "Книги и пособия",
    "patent": "Патенты и свидетельства",
    "dissertation": "Диссертации и авторефераты",
    "other": "Другие публикации",
}

SEARCH_TABS = {"all": "Все публикации", **PUBLICATIONS}
NIR_CATEGORIES = {
    **PUBLICATIONS,
    "conference": "Участие в конференциях",
    "event": "Организованные мероприятия",
    "award": "Дипломы и награды",
    "research": "Проекты НИР и гранты",
    "defense": "Участие в диссертациях",
}


def publication_type(label):
    label = label.casefold().replace("ё", "е")
    if re.search(r"патент|свидетельств|программа для эвм", label):
        return "patent"
    if re.search(r"диссертац|автореферат", label):
        return "dissertation"
    if re.search(r"конференц|симпозиум|конгресс|форум|материалы семинар", label):
        return "proceedings"
    if re.search(r"\bстатья\s+в\s+журнале|^научная статья$|^обзорная статья$", label):
        return "journal_article"
    if re.search(r"\b(?:статья|глава)\s+в\s+(?:сборнике|книге)", label):
        return "other"
    if re.search(r"монограф|пособие|учебник|^книга|сборник|справочник", label):
        return "book"
    return "other" if label else "unknown"


def result_category(row):
    return row.get("publication_type") if row.get("publication_type") in PUBLICATIONS else "other"


def filter_results(rows, category):
    return rows if category == "all" else [row for row in rows if result_category(row) == category]
