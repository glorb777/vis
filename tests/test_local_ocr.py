from io import BytesIO
import json
import os
from pathlib import Path
import subprocess

import pytest
from reportlab.pdfgen import canvas

from elibrary.local_ocr import LocalOcrError, ocr_first_page
from elibrary.pdf_authors import extract_authors_from_text


def _pdf():
    output = BytesIO()
    doc = canvas.Canvas(output)
    doc.drawString(50, 700, "First page for local OCR test")
    doc.showPage()
    doc.drawString(50, 700, "SECOND PAGE MUST NOT BE RENDERED")
    doc.showPage()
    doc.save()
    return output.getvalue()


@pytest.mark.parametrize("data", [b"", b"not PDF"])
def test_invalid_upload_is_controlled_error(data):
    with pytest.raises(LocalOcrError):
        ocr_first_page(data)


@pytest.mark.skipif(os.name != "nt", reason="Windows OCR wrapper")
def test_wrapper_uses_one_image_and_cleans_temp_files(monkeypatch):
    import elibrary.local_ocr as module
    seen = []

    def run(args, **kwargs):
        image_path = Path(args[args.index("-ImagePath") + 1])
        result_path = Path(args[args.index("-OutputPath") + 1])
        assert image_path.is_file()
        assert image_path.name == "first_page.png"
        assert list(image_path.parent.glob("*.png")) == [image_path]
        assert kwargs["timeout"] == 60
        seen.append(image_path.parent)
        result_path.write_text(json.dumps({"text": "Распознанный текст первой страницы"}), encoding="utf-8")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(module.subprocess, "run", run)
    assert ocr_first_page(_pdf()) == "Распознанный текст первой страницы"
    assert seen and not seen[0].exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows OCR wrapper")
def test_unavailable_russian_engine_is_controlled_error(monkeypatch):
    import elibrary.local_ocr as module

    def run(args, **kwargs):
        Path(args[args.index("-OutputPath") + 1]).write_text(json.dumps({"error": "Russian OCR language is not installed"}), encoding="utf-8")
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(LocalOcrError, match="Russian OCR"):
        ocr_first_page(_pdf())


def test_ocr_text_keeps_both_given_name_first_authors_and_rejects_bad_doi():
    text = """Цифровая конкурентоспособность региональной экономики
Татьяна Васильевна Миролюбова
РИНЦ Author ID: 384585
Марина Владимировна Радионова
DOI 10.17072/1994-9960-2025-З-З
EDN BCRMHT
Аннотация
Другой Автор Изтекста
DOI 10.17072/1994-9960-
2025-3-310-326.
"""
    roster = [{"id": "384585", "name": "Миролюбова Татьяна Васильевна"}, {"id": "12571", "name": "Радионова Марина Владимировна"}]
    result = extract_authors_from_text(text, roster)
    assert {c["author_id"] for c in result["candidates"]} == {"384585", "12571"}
    assert all(c["confidence"] == "medium" for c in result["candidates"])
    assert result["doi"] == "10.17072/1994-9960-2025-3-310-326"
    assert result["edn"] == "BCRMHT"


@pytest.mark.skipif(os.environ.get("RUN_LOCAL_OCR_TESTS") != "1", reason="Opt-in local Russian Windows OCR integration")
def test_installed_windows_ocr_reads_real_broken_text_pdf():
    path = Path.home() / "Desktop/elibery/elibrary_82998561_93416116.pdf"
    text = ocr_first_page(path.read_bytes())
    assert "Миролюбова" in text and "Радионова" in text
    result = extract_authors_from_text(text, [{"id": "384585", "name": "Миролюбова Татьяна Васильевна"}, {"id": "12571", "name": "Радионова Марина Владимировна"}])
    assert {c["author_id"] for c in result["candidates"]} == {"384585", "12571"}
