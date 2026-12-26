from pathlib import Path

import pytest

from elibrary.parser import ParserError, parse_article, parse_author_list


FIXTURES = Path(__file__).parent / "fixtures"


def test_sanitized_real_author_page_has_pagination_references_and_wrong_authorship():
    parsed = parse_author_list((FIXTURES / "author_list.html").read_text(encoding="utf-8"))
    assert parsed["author_id"] == "384585"
    assert parsed["total_records"] == 128
    assert len(parsed["items"]) == 100
    assert parsed["page"] == 1 and parsed["has_next"]
    assert parsed["items"][0]["year"] == 2027  # future dated source is preserved, not silently rewritten
    assert "Миролюбова" not in parsed["items"][0]["authors"]  # list membership cannot prove article authorship
    refs = [p for p in parsed["items"] if p["kind"] == "reference"]
    assert refs and all(p["url"] == "" for p in refs)
    article = next(i for i in parsed["items"] if i["id"] == "82998561")
    assert article["year"] == 2025
    assert article["publication_type"] == "journal_article"


def test_sanitized_real_article_scopes_author_and_organization():
    parsed = parse_article((FIXTURES / "article.html").read_text(encoding="utf-8"))
    assert parsed["id"] == "82998561"
    assert parsed["year"] == 2025
    assert parsed["doi"] == "10.17072/1994-9960-2025-3-310-326"
    assert len(parsed["authors"]) == 2
    assert parsed["authors"][0]["author_id"] == "384585"
    assert parsed["authors"][0]["full_name"] == "Миролюбова Татьяна Васильевна"
    assert parsed["authors"][1]["author_id"] is None
    assert parsed["authors"][0]["affiliation_indices"] == ["1"]
    assert parsed["affiliations"] == [{"index": "1", "name": "Пермский государственный национальный исследовательский университет"}]


def test_real_publication_types_keep_unproven_books_unknown():
    parsed = parse_author_list((FIXTURES / "author_list.html").read_text(encoding="utf-8"))
    by_id = {i["id"]: i for i in parsed["items"]}
    assert by_id["49275880"]["publication_type"] == "journal_article"  # contents link + compact №2
    assert by_id["88850308"]["publication_type"] == "proceedings"
    assert by_id["50081680"]["publication_type"] == "other"  # explicitly В книге:
    assert by_id["53814294"]["publication_type"] == "unknown"  # city/year are insufficient
    assert by_id["49873899"]["publication_type"] == "unknown"


@pytest.mark.parametrize("html", ['<title>Access denied</title>', '<input name="captcha">', '<title>Вход</title><form>Авторизация</form>'])
def test_access_or_login_never_becomes_empty_success(html):
    with pytest.raises(ParserError):
        parse_author_list(html)
    with pytest.raises(ParserError):
        parse_article(html)


def test_last_page_and_empty_list():
    html = '<title>Автор - Список публикаций</title><input name="pagenum" value="2">Всего найдено 0 <a href="javascript:goto_page(1)">1</a>'
    result = parse_author_list(html)
    assert result["items"] == [] and not result["has_next"] and result["page"] == 2


def test_query_list_does_not_claim_author_binding():
    html = '<title>Результаты поискового запроса</title><table><tr id="a12"><td>1</td><td><a href="item.asp?id=12"><b>Title 2020</b></a><i>Автор А.А.</i><br>2025.</td></tr></table>'
    result = parse_author_list(html)
    assert result["author_id"] is None
    assert result["items"][0]["year"] == 2025
    assert result["warnings"]


def test_duplicate_initials_do_not_receive_tooltip_identity():
    html = '<link rel="canonical" href="https://elibrary.ru/item.asp?id=1"><p class="bigtext">Title</p><table><tr><td>'
    html += '<div><span class="help">Иванов И.И.</span><img src="about_author.gif"><sup>1</sup></div>' * 2
    html += '<sup>1</sup><span class="help1">ПГНИУ</span></td></tr></table><div class="tooltip"><b>Иванов Иван Иванович</b><a href="author_profile.asp?authorid=4">Профиль</a></div>'
    assert all(a["author_id"] is None for a in parse_article(html)["authors"])


def test_fixture_has_no_private_sidebar_or_active_scripts():
    for path in FIXTURES.glob("*.html"):
        source = path.read_text(encoding="utf-8")
        assert "Персональная карточка пользователя" not in source and 'name="password"' not in source
        assert "<script" not in source and "onclick=" not in source


def test_current_article_byline_without_author_icons_and_with_journal_help_widgets():
    html = '''<html><link rel="canonical" href="https://elibrary.ru/item.asp?id=68582273">
    <table><tr><td><p class="bigtext">СРАВНИТЕЛЬНЫЙ АНАЛИЗ BITCOIN</p></td></tr>
    <tr><td><div><span class="help pointer"><b>ЕЖКИН В.Д.</b></span><sup>1</sup></div>
    <div><span class="help pointer"><b>РАДИОНОВА М.В.</b></span><sup>2</sup></div>
    <sup>1</sup><span class="help1 pointer">Другая организация</span>
    <sup>2</sup><span class="help1 pointer">Пермский государственный национальный исследовательский университет</span>
    </td></tr><tr><td>Год: 2024</td></tr>
    <tr><td><img class="imghelp help" src="but_orange_question.gif">Scopus: нет</td></tr></table></html>'''
    parsed = parse_article(html)
    assert parsed["year"] == 2024
    assert [a["name"] for a in parsed["authors"]] == ["ЕЖКИН В.Д.", "РАДИОНОВА М.В."]
    assert [a["affiliation_indices"] for a in parsed["authors"]] == [["1"], ["2"]]
    assert parsed["affiliations"] == [{"index": "1", "name": "Другая организация"}, {"index": "2", "name": "Пермский государственный национальный исследовательский университет"}]


def test_year_metadata_and_doi_link_fallbacks():
    html = '''<link rel="canonical" href="https://elibrary.ru/item.asp?id=1">
    <meta name="citation_publication_date" content="2026/11/12">
    <p class="bigtext">Статья</p><a href="https://doi.org/10.1234/article-2026">DOI</a>'''
    parsed = parse_article(html)
    assert parsed["year"] == 2026 and parsed["doi"] == "10.1234/article-2026"


def test_publication_has_no_doi_when_only_references_have_one():
    html = """<link rel="canonical" href="https://elibrary.ru/item.asp?id=1">
    <p class="bigtext">Статья</p><b>Список литературы:</b>
    <a href="https://doi.org/10.1234/reference">DOI</a>"""
    assert parse_article(html)["doi"] == ""


def test_org_without_own_index_never_borrows_last_coauthor_index():
    html = '''<link rel="canonical" href="https://elibrary.ru/item.asp?id=1"><p class="bigtext">Статья</p>
    <table><tr><td><div><span class="help"><b>Автор А.А.</b></span><sup>2</sup></div>
    <span class="help1">ПГНИУ</span></td></tr></table>'''
    assert parse_article(html)["affiliations"] == []


@pytest.mark.parametrize("label,expected", [("статья в журнале - научная статья", "journal_article"), ("глава в книге", "other")])
def test_article_publication_type_requires_explicit_source_label(label, expected):
    html = f'''<link rel="canonical" href="https://elibrary.ru/item.asp?id=1"><p class="bigtext">Статья</p>
    <table><tr><td>Тип:&nbsp;<font>{label}</font><span></span>Язык: русский</td></tr></table>'''
    assert parse_article(html)["publication_type"] == expected
    assert parse_article(html.replace("Тип:", "Описание:"))["publication_type"] == "unknown"
