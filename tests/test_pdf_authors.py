from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from elibrary.pdf_authors import PdfAuthorError, extract_pdf_authors


@pytest.fixture(scope="module")
def font():
    path = Path("C:/Windows/Fonts/arial.ttf")
    if not path.exists():
        pytest.skip("A Unicode font is required for Cyrillic PDF extraction tests")
    pdfmetrics.registerFont(TTFont("PdfAuthorsTestArial", str(path)))
    return "PdfAuthorsTestArial"


def pdf_bytes(pages, font="Helvetica"):
    output = BytesIO()
    doc = canvas.Canvas(output)
    for page in pages:
        y = 800
        for text in page:
            doc.setFont(font, 14)
            doc.drawString(50, y, text)
            y -= 22
        doc.showPage()
    doc.save()
    return output.getvalue()


def test_reads_only_first_page_and_never_selects_first_author():
    data = pdf_bytes([
        ["Forecasting cryptocurrency prices", "V.D. Ezhkin", "M.V. Radionova", "DOI: 10.1234/first-page", "Abstract. This paper examines forecasting."],
        ["Totally Different Title", "V.P. Maksimov", "EDN ABCDEF", "DOI: 10.1234/second-page"],
    ])
    result = extract_pdf_authors(data, [{"id": "12571", "name": "Радионова Марина Владимировна"}, {"id": "8164", "name": "Максимов Владимир Петрович"}])
    assert len(result["candidates"]) == 2
    assert {c["author_id"] for c in result["candidates"]} == {None, "12571"}
    assert result["doi"] == "10.1234/first-page"
    assert result["edn"] == ""
    assert "Different" not in result["text_excerpt"]
    assert "selected_author" not in result
    assert not result["needs_ocr"]


def test_full_cyrillic_names_and_initials_match_roster(font):
    roster = [{"id": "12571", "name": "Радионова Марина Владимировна"}]
    result = extract_pdf_authors(pdf_bytes([["Прогнозирование стоимости цифровых активов", "Радионова Марина Владимировна", "Аннотация. Исследование посвящено методам прогнозирования."]], font), roster)
    assert result["candidates"][0]["author_id"] == "12571"
    assert result["candidates"][0]["confidence"] == "high"


def test_given_name_first_full_transliteration_matches_roster():
    result = extract_pdf_authors(pdf_bytes([["Regional development and economic systems", "Marina Vladimirovna Radionova", "Abstract. We consider regional development."]]), [{"id": "12571", "name": "Радионова Марина Владимировна"}])
    assert result["candidates"][0]["author_id"] == "12571"
    assert "транслитерация" in result["candidates"][0]["evidence"]


def test_initials_collision_does_not_assign_roster_id():
    roster = [{"id": "1", "name": "Иванов Иван Иванович"}, {"id": "2", "name": "Иванов Илья Игоревич"}]
    result = extract_pdf_authors(pdf_bytes([["Economic dynamics in regional systems", "I.I. Ivanov", "Abstract. The authors consider regional systems."]]), roster)
    assert result["candidates"][0]["author_id"] is None
    assert result["candidates"][0]["confidence"] == "ambiguous"


def test_numbered_bibliography_before_new_article_is_not_byline():
    result = extract_pdf_authors(pdf_bytes([["1. Smith A.B., Jones C.D. A preceding article", "2. Ivanov I.I. Published research", "Fractional differential equations and systems", "V.P. Maksimov", "University of Somewhere"]]), [{"id": "8164", "name": "Максимов Владимир Петрович"}])
    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["author_id"] == "8164"


def test_blank_page_needs_ocr_and_does_not_use_metadata_author():
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.add_metadata({"/Author": "V.P. Maksimov"})
    writer.write(output)
    result = extract_pdf_authors(output.getvalue())
    assert result["needs_ocr"] and result["candidates"] == []


@pytest.mark.parametrize("data", [b"", b"not a pdf", b"%PDF-1.7\ncorrupted"])
def test_invalid_pdf_gives_controlled_error(data):
    with pytest.raises(PdfAuthorError):
        extract_pdf_authors(data)


def test_pdf_without_pages_gives_controlled_error():
    output = BytesIO()
    PdfWriter().write(output)
    with pytest.raises(PdfAuthorError, match="первой страницы"):
        extract_pdf_authors(output.getvalue())


def test_password_protected_pdf_gives_controlled_error():
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.encrypt("a-password")
    writer.write(output)
    with pytest.raises(PdfAuthorError):
        extract_pdf_authors(output.getvalue())


def test_doi_edn_from_first_page():
    result = extract_pdf_authors(pdf_bytes([["Economic evolution and growth models", "John Robert Smith", "DOI: 10.1234/example.2026", "EDN: ABCDEF", "Abstract. A study of economic growth."]]))
    assert result["doi"] == "10.1234/example.2026" and result["edn"] == "ABCDEF"


@pytest.mark.skipif(not (Path.home() / "Desktop/elibery/elibrary_82542639_53417642 (1).pdf").is_file(), reason="User PDF inputs are not distributed with the repository")
def test_real_first_pages_handle_bibliography_and_broken_font_layer():
    folder = Path.home() / "Desktop/elibery"
    roster = [{"id": "8164", "name": "Максимов Владимир Петрович"}, {"id": "12571", "name": "Радионова Марина Владимировна"}]
    result = extract_pdf_authors((folder / "elibrary_82542639_53417642 (1).pdf").read_bytes(), roster)
    assert [c["author_id"] for c in result["candidates"]] == ["8164"]
    assert result["title"] == "Теория абстрактного функционально-дифференциального уравнения и системы с дробной производной"
    result = extract_pdf_authors((folder / "elibrary_68591466_81814553.pdf").read_bytes(), roster)
    assert result["title"] == "ПРОГНОЗИРОВАНИЕ ЦЕНЫ BITCOIN"
    assert len(result["candidates"]) == 2
    result = extract_pdf_authors((folder / "elibrary_79710475_22242562.pdf").read_bytes(), roster)
    assert result["title"] == "Матрица Коши для системы с дробной производной и последействием"
    assert "Первая страница: В.П. Максимов" in result["candidates"][0]["evidence"]
    result = extract_pdf_authors((folder / "elibrary_82998561_93416116.pdf").read_bytes(), roster)
    assert result["needs_ocr"] and result["candidates"] == []
