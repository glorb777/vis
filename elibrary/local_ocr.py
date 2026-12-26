"""Optional, offline Windows OCR of the first PDF page only."""
from pathlib import Path
import json
import os
import subprocess
import tempfile


class LocalOcrError(ValueError):
    """The local OCR engine is unavailable or failed."""


def ocr_first_page(pdf_bytes):
    """Render page 1 and use the installed Windows Russian OCR, without network calls."""
    if not isinstance(pdf_bytes, (bytes, bytearray)) or not pdf_bytes or len(pdf_bytes) > 50 * 1024 * 1024:
        raise LocalOcrError("Ожидается непустой PDF размером не более 50 МБ.")
    if b"%PDF-" not in pdf_bytes[:1024]:
        raise LocalOcrError("Файл не содержит заголовка PDF.")
    if os.name != "nt":
        raise LocalOcrError("Локальный OCR настроен для Windows с установленным русским языком распознавания.")
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise LocalOcrError("Для локального OCR необходим pypdfium2.") from exc
    root = Path(__file__).resolve().parents[1]
    script = root / "tools" / "ocr_first_page.ps1"
    powershell = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not script.is_file() or not powershell.is_file():
        raise LocalOcrError("Обработчик Windows OCR недоступен на этом компьютере.")
    temp_root = root / ".local" / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="ocr-", dir=temp_root) as temp:
            image_path, result_path = Path(temp) / "first_page.png", Path(temp) / "result.json"
            with pdfium.PdfDocument(pdf_bytes) as document:
                if len(document) == 0:
                    raise LocalOcrError("PDF не содержит первой страницы.")
                page = document[0]
                try:
                    # The installed engine accepts dimensions up to 2600; keep margin.
                    scale = min(2.5, 2400 / max(page.get_width(), page.get_height()))
                    bitmap = page.render(scale=scale)
                    try:
                        bitmap.to_pil().save(image_path)
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            completed = subprocess.run(
                [str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), "-ImagePath", str(image_path), "-OutputPath", str(result_path)],
                capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if not result_path.is_file():
                raise LocalOcrError("Windows OCR не вернул результат. Проверьте установленный русский язык распознавания.")
            result = json.loads(result_path.read_text(encoding="utf-8-sig"))
            if completed.returncode != 0 or result.get("error"):
                raise LocalOcrError(str(result.get("error") or "Ошибка Windows OCR."))
            text = str(result.get("text", "")).strip()
            if not text:
                raise LocalOcrError("Локальный OCR не обнаружил читаемого текста на первой странице.")
            return text
    except LocalOcrError:
        raise
    except subprocess.TimeoutExpired as exc:
        raise LocalOcrError("Превышено время локального OCR первой страницы (60 секунд).") from exc
    except Exception as exc:
        raise LocalOcrError("Не удалось распознать первую страницу PDF локально.") from exc
