import shutil
import subprocess
from pathlib import Path
from PIL import Image
import pytesseract

from nova.config import settings
from nova.exceptions import OCRError
from nova.logger import log
from nova.utils.pdf import load_document_pages, pdf_to_images

_TESSERACT_CANDIDATES = ["/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", "/usr/bin/tesseract"]
_PDFTOTEXT_CANDIDATES = ["/opt/homebrew/bin/pdftotext", "/usr/local/bin/pdftotext", "/usr/bin/pdftotext"]


def _find_binary(name: str, candidates: list[str]) -> str:
    found = shutil.which(name)
    if found:
        return found
    for path in candidates:
        if Path(path).exists():
            return path
    return name


_tesseract_bin = _find_binary("tesseract", _TESSERACT_CANDIDATES)
_pdftotext_bin = _find_binary("pdftotext", _PDFTOTEXT_CANDIDATES)
pytesseract.pytesseract.tesseract_cmd = _tesseract_bin


class TesseractOCR:
    def __init__(self, lang: str = settings.tesseract_lang):
        self.lang = lang

    def _pdf_to_text(self, path: Path) -> str:
        """
        Use pdftotext (poppler) for PDFs with embedded vector text — far more
        accurate than rasterise-then-OCR for machine-generated documents.
        Falls back to Tesseract if pdftotext isn't available or returns nothing.
        """
        try:
            result = subprocess.run(
                [_pdftotext_bin, "-layout", str(path), "-"],
                capture_output=True, text=True, timeout=30,
            )
            text = result.stdout.strip()
            if text:
                log.info("ocr_pdftotext", path=str(path), chars=len(text))
                return text
        except Exception as exc:
            log.warning("pdftotext_failed", path=str(path), error=str(exc))

        # Fallback: rasterise + Tesseract
        log.info("ocr_fallback_tesseract", path=str(path))
        images = pdf_to_images(path)
        pages = [self._image_to_text(img) for img in images]
        return "\n\n--- PAGE BREAK ---\n\n".join(pages)

    def _image_to_text(self, img: Image.Image) -> str:
        try:
            return pytesseract.image_to_string(img, lang=self.lang, config="--psm 6 --oem 3")
        except Exception as exc:
            raise OCRError(f"Tesseract failed: {exc}") from exc

    def run_on_document(self, path: str | Path) -> str:
        p = Path(path)
        try:
            if p.suffix.lower() == ".pdf":
                text = self._pdf_to_text(p)
            else:
                img = Image.open(p).convert("RGB")
                text = self._image_to_text(img)

            log.info("ocr_complete", path=str(p), chars=len(text))
            return text
        except OCRError:
            raise
        except Exception as exc:
            raise OCRError(f"OCR pipeline failed: {exc}") from exc
