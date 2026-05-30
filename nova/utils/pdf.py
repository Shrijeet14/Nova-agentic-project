import base64
from pathlib import Path
from typing import List
from PIL import Image
from nova.exceptions import OCRError
from nova.logger import log


def pdf_to_images(path: str | Path, dpi: int = 200) -> List[Image.Image]:
    """Convert each PDF page to a PIL Image for vision LLM input."""
    try:
        from pdf2image import convert_from_path
        images = convert_from_path(str(path), dpi=dpi)
        log.debug("pdf_converted", path=str(path), pages=len(images))
        return images
    except Exception as exc:
        raise OCRError(f"PDF→image failed: {exc}") from exc


def image_to_base64(img: Image.Image, fmt: str = "PNG") -> str:
    """Encode a PIL Image as a base64 string for the OpenAI vision API."""
    import io
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def load_document_pages(path: str | Path) -> List[str]:
    """Return list of base64-encoded page images from a PDF or image file."""
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        imgs = pdf_to_images(p)
    else:
        imgs = [Image.open(p).convert("RGB")]
    return [image_to_base64(img) for img in imgs]
