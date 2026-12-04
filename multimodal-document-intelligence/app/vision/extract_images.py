"""Standalone image-understanding stage for existing PDF asset images."""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import resolve_path, settings
from app.core.ollama import describe_image
from app.vision.describe import parse_model_json

logger = logging.getLogger("mdi.vision.extract")


def _image_identity(page_number: int, element_id: str | None, image_path: str) -> str:
    return f"{page_number}:{element_id or ''}:{image_path}"


def resolve_image_path(
    image_path: str,
    document_id: str,
) -> Path | None:
    """Resolve a layout image path against project and document asset locations."""
    if not image_path:
        return None

    candidates: list[Path] = []
    raw = Path(image_path)

    if raw.is_absolute():
        candidates.append(raw)
    else:
        candidates.append(resolve_path(raw))

        assets_dir = resolve_path(settings.assets_dir)
        candidates.append(assets_dir / document_id / raw)
        candidates.append(assets_dir / document_id / raw.name)

    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate.resolve()

    return None


def get_caption(page: dict[str, Any], element: dict[str, Any]) -> str | None:
    """Get a caption linked directly or by an element's caption ID."""
    direct = element.get("caption")
    if direct:
        return str(direct).strip() or None

    caption_id = element.get("caption_element_id")
    if caption_id:
        for candidate in page.get("elements", []):
            if candidate.get("element_id") == caption_id:
                text = candidate.get("text")
                if text:
                    return str(text).strip()

    for candidate in page.get("elements", []):
        if candidate.get("type") not in {"figure_caption", "caption"}:
            continue
        bbox = candidate.get("bbox")
        element_bbox = element.get("bbox")
        if not bbox or not element_bbox:
            continue
        gap = bbox[1] - element_bbox[3]
        horizontal_overlap = min(bbox[2], element_bbox[2]) - max(bbox[0], element_bbox[0])
        if -4 <= gap <= 70 and horizontal_overlap > 0:
            text = candidate.get("text")
            if text:
                return str(text).strip()

    return None


def get_nearby_text(page: dict[str, Any], element_index: int, limit: int = 2) -> list[str]:
    """Collect nearby text-bearing elements in reading order."""
    elements = page.get("elements", [])
    skipped_types = {
        "page_furniture",
        "empty",
        "figure",
        "image",
        "figure_caption",
        "caption",
    }

    before: list[str] = []
    after: list[str] = []

    for index in range(max(0, element_index - limit), element_index):
        candidate = elements[index]
        if candidate.get("type") not in skipped_types:
            text = candidate.get("text")
            if text:
                before.append(str(text).strip())

    for index in range(element_index + 1, min(len(elements), element_index + limit + 1)):
        candidate = elements[index]
        if candidate.get("type") not in skipped_types:
            text = candidate.get("text")
            if text:
                after.append(str(text).strip())

    return before + after


def build_prompt(caption: str | None, nearby_text: Iterable[str]) -> str:
    context = "\n".join(text for text in nearby_text if text)
    caption_hint = f"Caption: {caption}\n" if caption else ""
    context_hint = f"Nearby text:\n{context}\n" if context else ""

    return (
        "Describe this extracted PDF image for document indexing. "
        "Do not invent content. "
        f"{caption_hint}{context_hint}"
        'Reply with JSON only: {"kind":"chart|diagram|photo|screenshot|logo|other",'
        '"description":"2-3 factual sentences",""key_data":"visible labels, values, trends, or empty"}'
    )


def parse_model_response(raw: str) -> dict[str, Any]:
    parsed = parse_model_json(raw)
    parsed["model_response"] = raw
    return parsed


def _save_atomic(output_path: Path, payload: dict[str, Any]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporary, output_path)


def extract_images(
    layout_path: str | Path,
    output_path: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Process extracted image/figure assets sequentially and save resumable results."""
    layout_path = Path(layout_path).resolve()
    if not layout_path.exists():
        raise FileNotFoundError(f"Layout JSON not found: {layout_path}")

    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    document_id = str(layout.get("document_id") or layout_path.stem)

    if output_path is None:
        output_path = layout_path.parent / f"{document_id}_image_details.json"
    else:
        output_path = Path(output_path)
        if not output_path.is_absolute():
            output_path = PROJECT_ROOT / output_path

    output_path = output_path.resolve()

    previous: dict[str, dict[str, Any]] = {}
    if output_path.exists() and not overwrite:
        try:
            previous_payload = json.loads(output_path.read_text(encoding="utf-8"))
            previous_items = previous_payload.get("images", previous_payload.get("results", []))
            for previous_item in previous_items:
                identity = _image_identity(
                    int(previous_item.get("page_number") or 0),
                    previous_item.get("element_id"),
                    str(previous_item.get("image_path") or ""),
                )
                previous[identity] = previous_item
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Could not resume existing image details: %s", exc)

    payload: dict[str, Any] = {
        "document_id": document_id,
        "vision_model": settings.vision_model,
        "layout_path": str(layout_path),
        "output_path": str(output_path),
        "images": [],
    }

    for page in layout.get("pages", []):
        page_number = int(page.get("page_number") or 0)
        elements = page.get("elements", [])

        for element_index, element in enumerate(elements):
            element_type = element.get("type")
            if element_type not in {"figure", "image"}:
                continue

            original_path = element.get("image_path")
            if not original_path:
                continue

            original_path = str(original_path)
            element_id = element.get("element_id")
            bbox = element.get("bbox")
            caption = get_caption(page, element)
            nearby_text = get_nearby_text(page, element_index)

            result: dict[str, Any] = {
                "element_id": element_id,
                "element_type": element_type,
                "vision_model": settings.vision_model,
                "page_number": page_number,
                "bbox": bbox,
                "image_path": original_path,
                "caption": caption,
                "nearby_text": nearby_text,
            }

            identity = _image_identity(page_number, element_id, original_path)
            previous_result = previous.get(identity)

            if (
                not overwrite
                and previous_result
                and previous_result.get("status") == "success"
            ):
                result.update(previous_result)
                result.update({
                    "element_id": element_id,
                    "element_type": element_type,
                    "page_number": page_number,
                    "bbox": bbox,
                    "image_path": original_path,
                    "caption": caption,
                    "nearby_text": nearby_text,
                    "status": "success",
                })
                payload["images"].append(result)
                _save_atomic(output_path, payload)
                continue

            resolved_path = resolve_image_path(original_path, document_id)
            if resolved_path is None:
                result.update({
                    "status": "skipped",
                    "error": f"Image file not found: {original_path}",
                })
                payload["images"].append(result)
                _save_atomic(output_path, payload)
                logger.warning("Skipping missing image: %s", original_path)
                continue

            try:
                image_bytes = resolved_path.read_bytes()
                prompt = build_prompt(caption, nearby_text)
                raw = describe_image(image_bytes, prompt)
                structured = parse_model_response(raw)
                result.update({
                    "status": "success",
                    "resolved_path": str(resolved_path),
                    **structured,
                })
            except Exception as exc:
                result.update({
                    "status": "error",
                    "resolved_path": str(resolved_path),
                    "error": str(exc),
                })
                logger.exception("Failed to describe image %s", original_path)

            payload["images"].append(result)
            _save_atomic(output_path, payload)

    payload["results"] = payload["images"]
    _save_atomic(output_path, payload)
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Describe extracted PDF images with Ollama")
    parser.add_argument("layout", nargs="?", help="Layout JSON path")
    parser.add_argument("--layout", dest="layout_option", help="Layout JSON path")
    parser.add_argument("-o", "--output", help="Output JSON path")
    parser.add_argument("--overwrite", action="store_true", help="Reprocess successful images")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    layout_path = args.layout_option or args.layout

    if not layout_path:
        parser.error("a layout JSON path is required")

    payload = extract_images(layout_path, args.output, args.overwrite)
    print(json.dumps({
        "document_id": payload["document_id"],
        "output_path": payload["output_path"],
        "image_count": len(payload["images"]),
    }, indent=2))
    return 0


if __name__ == "__main":
    raise SystemExit(main())
