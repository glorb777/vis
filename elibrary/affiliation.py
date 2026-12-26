"""Explainable affiliation matching with a dependency-free Mamdani inference engine.

The fuzzy score describes rule agreement, not a calibrated statistical probability.
"""
import re
import unicodedata

from rapidfuzz.fuzz import ratio, token_sort_ratio


ALIASES = (
    "ПГНИУ", "Пермский государственный национальный исследовательский университет",
    "Пермский государственный университет", "Perm State University",
    "Perm State National Research University",
)


def normalize(value):
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", value, re.UNICODE))


def _name_key(value):
    words = normalize(value).split()
    return (words[0], "".join(w[0] for w in words[1:])) if words else ("", "")


def _trap(x, a, b, c, d):
    if x < a or x > d:
        return 0.0
    if b <= x <= c:
        return 1.0
    if x < b:
        return (x - a) / (b - a) if b > a else 1.0
    return (d - x) / (d - c) if d > c else 1.0


def _terms(x):
    return (_trap(x, 0, 0, 30, 50), _trap(x, 30, 55, 55, 80), _trap(x, 65, 85, 100, 100))


def mamdani_score(similarity, evidence):
    """Nine complete rules, min implication, max aggregation, centroid on [0,99]."""
    s, k = _terms(similarity), _terms(evidence)
    rule_table = ((0, 1, 1), (1, 1, 2), (1, 2, 2))
    activation = [0.0, 0.0, 0.0]
    for i in range(3):
        for j in range(3):
            term = rule_table[i][j]
            activation[term] = max(activation[term], min(s[i], k[j]))
    outputs = ((0, 0, 15, 29), (30, 40, 60, 69), (70, 80, 95, 99))
    # A 0.1-point grid gives a reproducible numerical centroid without numpy/scikit-fuzzy.
    numerator = denominator = 0.0
    for step in range(991):
        x = step / 10
        mu = max(min(level, _trap(x, *shape)) for level, shape in zip(activation, outputs))
        numerator += x * mu
        denominator += mu
    if denominator == 0:
        raise ValueError("Fuzzy inputs must be within 0..100")
    return max(0, min(99, round(numerator / denominator)))


def _organization_score(value):
    normal = normalize(value)
    aliases = [normalize(a) for a in ALIASES]
    # Whole normalized organization names only: a similar foreign university is not exact.
    if normal in aliases:
        return 100, "Точное совпадение с утверждённым названием ПГНИУ."
    tokens = set(normal.split())
    # Both lexical scores concern the same alias before choosing the best alias.
    # Averaging preserves sensitivity to spelling and allows reordered words.
    s = max((ratio(normal, alias) + token_sort_ratio(normal, alias)) / 2 for alias in aliases)
    perm = "perm" in tokens or any(t.startswith("перм") for t in tokens)
    university = "university" in tokens or any(t.startswith("университет") for t in tokens)
    national = bool(tokens & {"национальный", "national"})
    research = bool(tokens & {"исследовательский", "research"})
    k = 40 * perm + 30 * university + 15 * national + 15 * research
    score = mamdani_score(s, k)
    if normal in {"пгу", "psu"}:
        score = max(30, min(69, score))
    # Explicit branch mentions remain ambiguous until branch policy is approved.
    if any(term in normal for term in ("филиал", "branch")):
        score = min(69, max(30, score))
    if not perm and not (tokens & {"пгниу", "пгу", "psu"}):
        score = min(29, score)
    return score, f"Мамдани: сходство названия {s:.1f}/100 (среднее RapidFuzz ratio и token_sort_ratio для лучшего варианта), отличительные признаки {k}/100; итог {score}/100."


def check_article(article, target_id="384585", target_name="Миролюбова Татьяна Васильевна", trusted_list=True):
    def result(status, score, category, affiliation, explanation, verified=False):
        return {"status": status, "score": score, "category": category, "affiliation": affiliation,
                "explanation": explanation, "author_verified": verified}
    authors = article.get("authors", [])
    matched = [a for a in authors if str(a.get("author_id") or "") == str(target_id)]
    basis = "AuthorID"
    if not matched:
        # A conflicting explicit ID must never be overridden by a matching name.
        matched = [a for a in authors if not a.get("author_id") and a.get("full_name") and normalize(a["full_name"]) == normalize(target_name)]
        basis = "полное ФИО"
    if not matched and trusted_list:
        matched = [a for a in authors if not a.get("author_id") and _name_key(a.get("name", "")) == _name_key(target_name)]
        basis = "единственное совпадение фамилии и инициалов в доверенном списке автора"
    if len(matched) != 1:
        return result("insufficient", None, "Недостаточно данных", "", "Нельзя однозначно установить проверяемого автора в статье.")
    indices = {str(i) for i in matched[0].get("affiliation_indices", [])}
    by_index = {str(a["index"]): a["name"] for a in article.get("affiliations", []) if a.get("name")}
    names = [by_index[i] for i in indices if i in by_index]
    if not names:
        return result("insufficient", None, "Недостаточно данных", "", f"Автор установлен ({basis}), но связанные с ним аффилиации отсутствуют.", True)
    scores = [_organization_score(n) for n in names]
    score, why = max(scores, key=lambda pair: pair[0])
    affiliation = "; ".join(names)
    if score == 100:
        return result("confirmed", 100, "Явное совпадение", affiliation, f"Автор установлен: {basis}. {why}", True)
    if indices - set(by_index):
        return result("insufficient", None, "Недостаточно данных", affiliation, "Часть связанных с автором организаций не извлечена; отрицательный вывод невозможен.", True)
    if score >= 70:
        return result("review", score, "Вероятное совпадение", affiliation, why + " Требуется ручная проверка.", True)
    if score >= 30:
        return result("review", score, "Сомнительное совпадение", affiliation, why + " Требуется ручная проверка.", True)
    return result("not_found", score, "Отсутствие совпадения", affiliation, why + " ПГНИУ не выявлен в извлечённых аффилиациях автора.", True)
