"""Discrete evidence score requested for the five-point verification MVP.

This 0/25/50/100 scale records available evidence. It is neither a probability
nor the earlier continuous fuzzy affiliation score. Callers must establish name
and affiliation evidence on the publication, never infer it from a profile.
"""

NAME_LEVELS = frozenset({"none", "initials", "full", "author_id"})
AFFILIATION_LEVELS = frozenset({"none", "unlinked_pgniu", "linked_pgniu", "other", "unknown"})


def evaluate_confidence(*, name_level, affiliation_level, data_available=True):
    """Return an explainable result; missing/blocked data never becomes 0."""
    if name_level not in NAME_LEVELS:
        raise ValueError("Неизвестный уровень совпадения автора")
    if affiliation_level not in AFFILIATION_LEVELS:
        raise ValueError("Неизвестный уровень подтверждения аффилиации")
    if not data_available or affiliation_level == "unknown":
        return {
            "score": None, "category": "Недостаточно данных", "status": "insufficient",
            "explanation": "Страница или текст недоступны либо аффилиацию нельзя установить. Оценка не рассчитана; это не отсутствие совпадения.",
        }
    name_matched = name_level != "none"
    linked = affiliation_level == "linked_pgniu"
    organization_present = affiliation_level in {"linked_pgniu", "unlinked_pgniu"}
    if name_level in {"full", "author_id"} and linked:
        identity = "AuthorID" if name_level == "author_id" else "полное ФИО"
        return {
            "score": 100, "category": "Полное совпадение", "status": "confirmed",
            "explanation": f"В публикации подтверждены {identity} выбранного автора и его связь с ПГНИУ. Оценка по двум признакам — 100 из 100.",
        }
    if name_level == "initials" and linked:
        return {
            "score": 50, "category": "Фамилия и инициалы и ПГНИУ", "status": "review",
            "explanation": "Совпали фамилия и инициалы; аффилиация ПГНИУ связана с этой записью автора. Полное ФИО или AuthorID не подтверждены: 50 из 100, требуется ручная проверка.",
        }
    if name_matched or organization_present:
        if affiliation_level == "unlinked_pgniu":
            reason = "ПГНИУ указан в статье, но его связь с выбранным автором не установлена."
        elif linked:
            reason = "Имеются сведения об аффилиации ПГНИУ, но совпадение выбранного автора не подтверждено."
        elif affiliation_level == "other":
            reason = "Автор совпал, но в доступной аффилиации указана другая организация; ПГНИУ для него не подтверждён."
        else:
            reason = "Совпадение автора установлено, но аффилиация ПГНИУ не найдена в доступных данных."
        return {
            "score": 25, "category": "Частичное совпадение", "status": "review",
            "explanation": reason + " 25 из 100; требуется ручная проверка.",
        }
    return {
        "score": 0, "category": "Совпадение не найдено", "status": "not_found",
        "explanation": "В доступном тексте не найдено совпадение выбранного автора и не выявлен ПГНИУ. Оба признака отсутствуют: 0 из 100. Это вывод по проверенным данным, а не результат ошибки доступа.",
    }
