from copy import deepcopy
from pathlib import Path

import pytest

from elibrary.affiliation import ALIASES, check_article, mamdani_score
from elibrary.parser import parse_article


def article(name="ПГНИУ", author_id="384585", indices=None):
    return {"authors": [{"name": "Миролюбова Т.В.", "full_name": "", "author_id": author_id,
                         "affiliation_indices": ["1"] if indices is None else indices}],
            "affiliations": [{"index": "1", "name": name}]}


@pytest.mark.parametrize("name", ALIASES)
def test_exact_variants_confirm(name):
    result = check_article(article(name), trusted_list=False)
    assert result["score"] == 100 and result["status"] == "confirmed"
    assert result["author_verified"]


def test_real_card_confirms_expected_author():
    source = (Path(__file__).parent / "fixtures" / "article.html").read_text(encoding="utf-8")
    result = check_article(parse_article(source), trusted_list=False)
    assert result["status"] == "confirmed" and result["score"] == 100


def test_nfkc_compatibility_characters_and_punctuation_exact_match():
    result = check_article(article("Ｐｅｒｍ　Ｓｔａｔｅ　Ｕｎｉｖｅｒｓｉｔｙ"))
    assert result["score"] == 100


def test_reordered_words_use_explained_rapidfuzz_feature_without_exact_confirmation():
    result = check_article(article("Университет Пермский государственный"))
    assert result["status"] == "review" and 30 <= result["score"] <= 99
    assert "RapidFuzz" in result["explanation"]


def test_unknown_is_not_zero():
    for value in (article(indices=[]), {"authors": [], "affiliations": []}, article(name="")):
        result = check_article(value)
        assert result["status"] == "insufficient" and result["score"] is None


def test_coauthor_affiliation_is_not_target_affiliation():
    value = article("Московский государственный университет")
    value["authors"].append({"name": "Другой А.А.", "author_id": "999", "affiliation_indices": ["2"]})
    value["affiliations"].append({"index": "2", "name": "ПГНИУ"})
    result = check_article(value)
    assert result["status"] == "not_found" and result["score"] < 30


def test_conflicting_explicit_author_id_cannot_be_overridden():
    result = check_article(article(author_id="999"), trusted_list=True)
    assert result["status"] == "insufficient"


def test_initials_need_trusted_list_and_unique_match():
    value = article(author_id=None)
    assert check_article(value, trusted_list=False)["status"] == "insufficient"
    assert check_article(value, trusted_list=True)["status"] == "confirmed"
    value["authors"].append(deepcopy(value["authors"][0]))
    assert check_article(value)["status"] == "insufficient"


def test_missing_one_organization_prevents_negative_but_not_positive():
    assert check_article(article("МГУ", indices=["1", "2"]))["score"] is None
    assert check_article(article("ПГНИУ", indices=["1", "2"]))["score"] == 100


@pytest.mark.parametrize("name", ["ПГУ", "PSU", "Пермский национальный исследовательский университет", "Филиал Пермского государственного университета"])
def test_uncertain_names_go_to_review(name):
    result = check_article(article(name))
    assert result["status"] == "review" and 30 <= result["score"] <= 99


def test_mamdani_covers_domain_is_reproducible_and_never_returns_exact100():
    for similarity in range(0, 101, 5):
        for evidence in range(0, 101, 5):
            score = mamdani_score(similarity, evidence)
            assert 0 <= score <= 99
    assert mamdani_score(0, 0) < 30
    assert 30 <= mamdani_score(55, 55) <= 69
    assert 70 <= mamdani_score(100, 100) <= 99
    assert mamdani_score(83, 72) == mamdani_score(83, 72)
