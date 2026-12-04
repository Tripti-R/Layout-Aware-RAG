"""Turn figure regions of a PDF into searchable text with a vision model."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import pymupdf

from app.core.config import settings
from app.core.ollama import describe_image

logger = logging.getLogger("mdi.vision")

PROMPT = (
    "You are describing a figure from a document so it can be found by text search. "
    "{caption}"
    'Reply with JSON only: {{"kind": "chart|diagram|photo|screenshot|logo|other", '
    '"description": "2-3 sentences", '
    '"key_data": "axis labels, legend entries, visible numbers, trends; empty if none"}}. '
    "Never guess values you cannot read."
)


def crop_region(pdf_path: Path, page_number: int, bbox, dpi: int = 200, pad: float = 4.0) -> bytes:
    """Render one rectangular region of a page as PNG bytes."""
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_number - 1]
        clip = (pymupdf.Rect(bbox) + (-pad, -pad, pad, pad)) & page.rect
        return page.get_pixmap(dpi=dpi, clip=clip, alpha=False).tobytes("png")


def parse_model_json(raw: str) -> dict:
    """Parse the model reply; fall back to treating it as a plain description."""
    try:
        data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        if isinstance(data, dict):
            return {
                "kind": str(data.get("kind", "other")).lower(),
                "description": str(data.get("description", "")).strip(),
                "key_data": str(data.get("key_data", "")).strip(),
            }
    except ValueError:
        pass
    return {"kind": "other", "description": raw.strip(), "key_data": ""}


def describe_figure(
    pdf_path: Path,
    page_number: int,
    bbox,
    cache_dir: Path,
    caption: str | None = None,
) -> dict | None:
    """
    Describe one figure. Returns None for tiny figures or logos.

    The crop and the model answer are cached by image hash, so re-running
    a document does not call the vision model again.
    """
    x0, y0, x1, y1 = bbox
    minimum = settings.vlm_min_figure_pt
    if (x1 - x0) < minimum or (y1 - y0) < minimum:
        return None

    png = crop_region(pdf_path, page_number, bbox, dpi=settings.pdf_render_dpi)
    cache_identity = (
        f"{pdf_path.stem}:{settings.vision_model}:"
        f"{hashlib.sha1(png).hexdigest()}"
    )
    key = hashlib.sha1(cache_identity.encode("utf-8")).hexdigest()[:16]
    cache_dir.mkdir(parents=True, exist_ok=True)

    json_file = cache_dir / f"{key}.json"
    png_file = cache_dir / f"{key}.png"
    png_file.write_bytes(png)

    if json_file.exists():
        data = json.loads(json_file.read_text(encoding="utf-8"))
        data.setdefault("vision_model", settings.vision_model)
    else:
        caption_hint = f"Its caption is: {caption!r}. " if caption else ""
        raw = describe_image(png, PROMPT.format(caption=caption_hint))
        data = parse_model_json(raw)
        data["vision_model"] = settings.vision_model
        json_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    if data["kind"] == "logo":
        return None

    return {**data, "image_file": png_file.name}
