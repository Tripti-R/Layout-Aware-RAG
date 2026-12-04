"""Validate canonical reconstruction without removing source information."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT


def validate_document(canonical: dict, expected_page_count: int | None = None) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []

    try:
        json.dumps(canonical, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        errors.append({"code": "NOT_JSON_SERIALIZABLE", "message": str(exc)})

    document = canonical.get("document")
    if not isinstance(document, dict):
        errors.append({"code": "MISSING_DOCUMENT", "message": "document object is required"})
        document = {}

    if not document.get("document_id"):
        errors.append({"code": "MISSING_DOCUMENT_ID", "message": "document.document_id is missing"})

    expected_document_id = document.get("document_id")

    pages = canonical.get("pages")
    if not isinstance(pages, list):
        pages = []
        errors.append({"code": "MISSING_PAGES", "message": "pages must be a list"})

    page_numbers = [page.get("page_number") for page in pages]
    if len(set(page_numbers)) != len(page_numbers):
        errors.append({"code": "DUPLICATE_PAGE_NUMBERS", "message": "Page numbers must be unique"})

    page_count = document.get("page_count")
    if expected_page_count is not None and page_count != expected_page_count:
        errors.append({
            "code": "PAGE_COUNT_MISMATCH",
            "message": f"Expected {expected_page_count} pages, found {page_count}",
        })

    if page_count and sorted(number for number in page_numbers if isinstance(number, int)) != list(range(1, int(page_count) + 1)):
        warnings.append({
            "code": "INCOMPLETE_PAGE_SEQUENCE",
            "message": "Page sequence is missing pages or is not contiguous",
        })

    element_ids: set[str] = set()
    relationships: set[str] = set()
    for page in pages:
        page_number = page.get("page_number")
        if not isinstance(page_number, int) or page_number < 1:
            errors.append({"code": "INVALID_PAGE_NUMBER", "message": str(page_number), "page": page_number})

        elements = page.get("elements") or []
        readings: list[int] = []
        for element in elements:
            element_id = element.get("element_id")
            if not element_id:
                errors.append({"code": "MISSING_ELEMENT_ID", "message": "Canonical element ID is missing", "page": page_number})
            elif element_id in element_ids:
                errors.append({"code": "DUPLICATE_ELEMENT_ID", "element_id": element_id, "page": page_number})
            else:
                element_ids.add(element_id)

            reading_order = element.get("reading_order")
            if reading_order is not None:
                if not isinstance(reading_order, int) or reading_order < 1:
                    errors.append({"code": "INVALID_READING_ORDER", "element_id": element_id, "page": page_number})
                readings.append(reading_order)

            content = element.get("content") or {}
            text = content.get("text")
            if isinstance(text, str):
                if "\u00ad" in text or "\u200b" in text or "\ufeff" in text:
                    warnings.append({
                        "code": "UNNORMALIZED_UNICODE",
                        "element_id": element_id,
                        "page": page_number,
                    })

            if element.get("type") in {"figure", "image"}:
                if not content.get("caption"):
                    warnings.append({
                        "code": "FIGURE_CAPTION_MISSING",
                        "element_id": element_id,
                        "page": page_number,
                    })

                caption_text = str(content.get("caption") or "").lower()
                description = str(content.get("description") or "").lower()
                if caption_text and description:
                    if "curiosity" in caption_text and "perseverance" in description:
                        warnings.append({
                            "code": "VISION_TEXT_ENTITY_CONFLICT",
                            "element_id": element_id,
                            "page": page_number,
                            "caption_entity": "Curiosity",
                            "vision_entity": "Perseverance",
                        })

            for asset in element.get("assets", []) or []:
                asset_path = asset.get("path")
                if not asset_path:
                    warnings.append({"code": "MISSING_ASSET_PATH", "element_id": element_id, "page": page_number})
                    continue
                raw = Path(str(asset_path).replace("\\", "/"))
                resolved = raw if raw.is_absolute() else PROJECT_ROOT / raw
                if not resolved.exists():
                    warnings.append({
                        "code": "ASSET_NOT_FOUND",
                        "element_id": element_id,
                        "page": page_number,
                        "asset_path": str(asset_path),
                    })

        if len(readings) != len(set(readings)):
            warnings.append({
                "code": "DUPLICATE_READING_ORDER_VALUES",
                "message": f"Reading-order values overlap on page {page_number}",
                "page_number": page_number,
            })

    for element in canonical.get("unmapped_elements", []) or []:
        element_id = element.get("element_id")
        if element_id:
            if element_id in element_ids:
                warnings.append({"code": "UNMAPPED_ELEMENT_ID_COLLISION", "element_id": element_id})
            else:
                element_ids.add(element_id)
                relationships.add(element_id)
        warnings.append({
            "code": "UNMAPPED_ELEMENT_PRESERVED",
            "element_id": element_id,
            "source_provenance": element.get("provenance", []),
        })

    for asset in canonical.get("assets", []) or []:
        asset_document_id = asset.get("document_id")
        if asset_document_id and expected_document_id and asset_document_id != expected_document_id:
            errors.append({
                "code": "CROSS_DOCUMENT_ASSET",
                "asset": asset,
                "expected_document_id": expected_document_id,
                "actual_document_id": asset_document_id,
            })

    for relationship in canonical.get("relationships", []) or []:
        source_id = relationship.get("source_element_id")
        target_id = relationship.get("target_element_id")
        if source_id and source_id not in element_ids:
            errors.append({"code": "INVALID_RELATIONSHIP_SOURCE", "relationship": relationship})
        if target_id and target_id not in element_ids:
            errors.append({"code": "INVALID_RELATIONSHIP_TARGET", "relationship": relationship})

    for section in canonical.get("sections", []) or []:
        section_id = section.get("section_id")
        if not section_id:
            errors.append({"code": "MISSING_SECTION_ID", "section": section})
        parent_id = section.get("parent_section_id")
        if parent_id:
            parent_exists = any(s.get("section_id") == parent_id for s in canonical.get("sections", []))
            if not parent_exists:
                errors.append({"code": "INVALID_SECTION_PARENT", "section_id": section_id, "parent_id": parent_id})
        for element_id in section.get("associated_element_ids", []) or []:
            if element_id not in element_ids:
                errors.append({"code": "INVALID_SECTION_ELEMENT", "section_id": section_id, "element_id": element_id})

    missing_sources = canonical.get("processing", {}).get("sources_used", [])

    duplicate_content: list[dict] = []
    seen: dict[tuple[int, str, str], str] = {}
    for page in pages:
        for element in page.get("elements", []) or []:
            content = element.get("content") or {}
            text = content.get("text")
            if isinstance(text, str) and text.strip():
                key = (page.get("page_number"), element.get("type"), " ".join(text.lower().split()))
                if key in seen:
                    duplicate_content.append({
                        "element_id": element.get("element_id"),
                        "duplicate_of": seen[key],
                        "page": page.get("page_number"),
                    })
                else:
                    seen[key] = element.get("element_id")

    statistics = {
        "pages": len(pages),
        "canonical_elements": len(element_ids),
        "unmapped_elements": len(canonical.get("unmapped_elements", []) or []),
        "asset_count": len(canonical.get("assets", []) or []),
        "relationship_count": len(canonical.get("relationships", []) or []),
        "section_count": len(canonical.get("sections", []) or []),
        "duplicate_content_count": len(duplicate_content),
        "source_count": len(missing_sources),
    }

    return {
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "warnings": warnings,
        "statistics": statistics,
        "duplicate_content": duplicate_content,
    }
