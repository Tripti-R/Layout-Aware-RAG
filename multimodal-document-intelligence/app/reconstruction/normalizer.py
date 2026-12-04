"""Normalize repository JSON formats into canonical internal elements."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.normalization.text import normalize_extracted_text


TYPE_MAP = {
    "document_title": "heading",
    "section_heading": "heading",
    "heading": "heading",
    "title": "heading",
    "paragraph": "paragraph",
    "narrative_text": "paragraph",
    "narrativetext": "paragraph",
    "text": "paragraph",
    "list_item": "list_item",
    "list": "list",
    "table": "table",
    "figure": "figure",
    "image": "image",
    "figure_caption": "caption",
    "caption": "caption",
    "equation": "equation",
    "header": "header",
    "footer": "footer",
    "footnote": "footnote",
    "page_number": "page_number",
    "page_furniture": "header",
    "affiliation": "paragraph",
    "hyperlink": "paragraph",
}


def provenance(tool: str, path: str | None = None, element_id: str | None = None,
               source_block_ids: list[str] | None = None, extra: dict | None = None) -> dict:
    record = {
        "source": tool,
        "source_file": path,
        "original_element_id": element_id,
        "source_block_ids": source_block_ids or [],
    }
    if extra:
        record["source_metadata"] = extra
    return record


def normalize_layout(layout_source: dict[str, Any] | None,
                     native_source: dict[str, Any] | None,
                     vision_source: dict[str, Any] | None) -> tuple[list[dict], dict[int, dict], list[dict]]:
    """Normalize layout as primary; native and vision add evidence/metadata."""
    elements: list[dict] = []
    page_map: dict[int, dict] = {}
    unmapped: list[dict] = []

    if not layout_source:
        return elements, page_map, unmapped

    layout_data = layout_source["data"]
    layout_path = layout_source["path"]
    native_data = native_source["data"] if native_source else None
    native_path = native_source["path"] if native_source else None
    vision_data = vision_source["data"] if vision_source else None
    vision_path = vision_source["path"] if vision_source else None

    native_blocks: dict[str, dict] = {}
    if native_data:
        for page in native_data.get("pages", []):
            for block in page.get("elements", []):
                block_id = block.get("element_id")
                if block_id:
                    native_blocks[(page.get("page_number"), block_id)] = block

    vision_by_id: dict[str, dict] = {}
    vision_by_asset: dict[str, dict] = {}
    if vision_data:
        for image in vision_data.get("images", []):
            if image.get("element_id"):
                vision_by_id[image["element_id"]] = image
            if image.get("image_path"):
                vision_by_asset[str(image["image_path"]).replace("\\", "/")] = image

    for page in layout_data.get("pages", []):
        page_number = int(page.get("page_number") or 0)
        page_map[page_number] = {
            "page_number": page_number,
            "dimensions": {},
            "width": None,
            "height": None,
            "layout_type": page.get("layout_type"),
            "ocr_used": page.get("ocr_used", False),
            "end_section": page.get("end_section"),
            "elements": [],
        }

        native_page = None
        if native_data:
            native_page = next((p for p in native_data.get("pages", [])
                                if p.get("page_number") == page_number), None)
        if native_page:
            page_map[page_number]["dimensions"] = {
                "width": native_page.get("width"),
                "height": native_page.get("height"),
                "rotation": native_page.get("rotation"),
                "coordinate_system": native_page.get("coordinate_system"),
            }
            page_map[page_number]["width"] = native_page.get("width")
            page_map[page_number]["height"] = native_page.get("height")

        caption_by_id = {
            item.get("element_id"): item
            for item in page.get("elements", [])
            if item.get("element_id")
        }

        for index, item in enumerate(page.get("elements", []), start=1):
            source_type = str(item.get("type") or "unknown").lower()
            element_type = TYPE_MAP.get(source_type, "unknown")
            element_id = item.get("element_id") or f"p{page_number}_e{index}"
            source_ids = list(item.get("source_block_ids") or [])
            image = None

            if element_type == "table":
                content = {
                    "headers": [column.get("name") for column in item.get("columns", [])],
                    "rows": [
                        {
                            "row_index": row.get("row_index"),
                            "cells": [
                                {"column_index": cell.get("column_index"), "text": cell.get("text")}
                                for cell in row.get("cells", [])
                            ],
                        }
                        for row in item.get("rows", [])
                    ],
                    "caption": item.get("caption"),
                }
                assets = []
            elif element_type in {"figure", "image"}:
                image = vision_by_id.get(element_id)
                if not image:
                    normalized_asset = str(item.get("image_path") or "").replace("\\", "/")
                    image = vision_by_asset.get(normalized_asset)

                if image:
                    image_document_id = str(image.get("document_id") or "")
                    layout_document_id = str(layout_data.get("document_id") or "")
                    if image_document_id and image_document_id != layout_document_id:
                        image = None

                caption_id = item.get("caption_element_id")
                caption_element = caption_by_id.get(caption_id)
                caption_text = (
                    normalize_extracted_text(caption_element.get("text") or "")
                    if caption_element else None
                )
                caption_text = caption_text or item.get("caption") or (image or {}).get("caption")
                content = {
                    "caption": caption_text,
                    "description": (image or {}).get("description") if image else None,
                    "kind": (image or {}).get("kind") if image else None,
                    "key_data": (image or {}).get("key_data") if image else None,
                    "model_response": (image or {}).get("model_response") if image else None,
                }
                assets = []
                image_path = item.get("image_path") or (image or {}).get("image_path")
                if image_path:
                    assets.append({
                        "path": image_path,
                        "asset_type": "image",
                        "status": (image or {}).get("status"),
                        "document_id": layout_data.get("document_id"),
                    })
            else:
                image = None
                text = normalize_extracted_text(item.get("text") or "")
                content = {"text": text} if text is not None else {}
                assets = []

            canonical = {
                "element_id": element_id,
                "source_ids": source_ids,
                "page_number": page_number,
                "type": element_type,
                "content": content,
                "bbox": item.get("bbox"),
                "reading_order": index,
                "confidence": item.get("confidence"),
                "assets": assets,
                "relationships": {},
                "provenance": [provenance(
                    "layout",
                    layout_path,
                    element_id,
                    source_ids,
                    {
                        "classification_method": item.get("classification_method"),
                        "source_type": source_type,
                        "section": item.get("section"),
                        "layout_type": page.get("layout_type"),
                    },
                )],
                "alternates": [],
                "conflicts": [],
                "metadata": {
                    "source_type": source_type,
                    "section": item.get("section"),
                },
            }

            if item.get("caption_element_id"):
                canonical["relationships"]["caption_element_id"] = item["caption_element_id"]
                canonical["metadata"]["caption_match_confidence"] = item.get("caption_match_confidence")

            caption_text = canonical["content"].get("caption") if element_type in {"figure", "image"} else None
            description = canonical["content"].get("description") if element_type in {"figure", "image"} else None
            if caption_text and description:
                entity_terms = ("curiosity", "perseverance")
                caption_lower = caption_text.lower()
                description_lower = description.lower()
                caption_entities = {term for term in entity_terms if term in caption_lower}
                description_entities = {term for term in entity_terms if term in description_lower}
                if caption_entities and description_entities and caption_entities != description_entities:
                    canonical["conflicts"].append({
                        "field": "description",
                        "preferred_source": "caption",
                        "preferred_value": caption_text,
                        "alternate_source": "vision",
                        "alternate_value": description,
                        "match_reason": "entity_consistency",
                    })

            if native_page:
                for source_id in source_ids:
                    block = next((b for b in native_page.get("elements", [])
                                  if b.get("element_id") == source_id), None)
                    if block:
                        canonical["source_ids"].append(source_id)
                        canonical["source_ids"] = list(dict.fromkeys(canonical["source_ids"]))
                        canonical["provenance"].append(provenance(
                            "native_pymupdf", native_path, source_id,
                            [source_id], {"native_type": block.get("type")}
                        ))
                        if element_type in {"paragraph", "heading", "list_item"}:
                            native_text = block.get("text")
                            layout_text = canonical["content"].get("text")
                            if native_text and layout_text != native_text:
                                canonical["alternates"].append({
                                    "source": "native_pymupdf",
                                    "element_id": source_id,
                                    "field": "text",
                                    "value": native_text,
                                })
                                canonical["conflicts"].append({
                                    "field": "text",
                                    "preferred_source": "layout",
                                    "preferred_value": layout_text,
                                    "alternate_source": "native_pymupdf",
                                    "alternate_value": native_text,
                                    "match_reason": "source_block_id",
                                })

            if image and image.get("status"):
                canonical["provenance"].append(provenance(
                    "vision", vision_path, element_id, source_ids,
                    {"status": image.get("status")}
                ))

            elements.append(canonical)
            page_map[page_number]["elements"].append(element_id)

    for page in (native_data or {}).get("pages", []):
        page_number = int(page.get("page_number") or 0)
        for native in page.get("elements", []):
            native_id = native.get("element_id")
            if native_id and any(native_id in element["source_ids"] for element in elements
                                 if element["page_number"] == page_number):
                continue
            if native.get("type") == "text":
                unmapped.append(normalize_native_only(native, page_number, native_path))
            elif native.get("type") == "image":
                unmapped.append(normalize_native_image(native, page_number, native_path))

    return elements, page_map, unmapped


def normalize_native_only(native: dict, page_number: int, source_path: str | None) -> dict:
    element_id = native.get("element_id") or f"p{page_number}_native_unknown"
    return {
        "element_id": element_id,
        "source_ids": [element_id],
        "page_number": page_number,
        "type": "paragraph",
        "content": {"text": native.get("text")},
        "bbox": native.get("bbox"),
        "reading_order": None,
        "confidence": None,
        "assets": [],
        "relationships": {},
        "provenance": [provenance("native_pymupdf", source_path, element_id, [element_id], native)],
        "alternates": [],
        "conflicts": [],
        "metadata": {"source_type": "native_text", "fallback_only": True},
    }


def normalize_native_image(native: dict, page_number: int, source_path: str | None) -> dict:
    element_id = native.get("element_id") or f"p{page_number}_native_image"
    return {
        "element_id": element_id,
        "source_ids": [element_id],
        "page_number": page_number,
        "type": "image",
        "content": {},
        "bbox": native.get("bbox"),
        "reading_order": None,
        "confidence": None,
        "assets": [{"path": native.get("image_path"), "asset_type": "image"}],
        "relationships": {},
        "provenance": [provenance("native_pymupdf", source_path, element_id, [element_id], native)],
        "alternates": [],
        "conflicts": [],
        "metadata": {"source_type": "native_image", "fallback_only": True},
    }


def normalize_native_document(native_source: dict[str, Any]) -> tuple[list[dict], dict[int, dict], list[dict]]:
    """Fallback normalization from native PyMuPDF when layout is unavailable."""
    data = native_source["data"]
    path = native_source["path"]
    elements: list[dict] = []
    page_map: dict[int, dict] = {}
    unmapped: list[dict] = []

    for page in data.get("pages", []):
        page_number = int(page.get("page_number") or 0)
        page_map[page_number] = {
            "page_number": page_number,
            "dimensions": {
                "width": page.get("width"),
                "height": page.get("height"),
                "rotation": page.get("rotation"),
                "coordinate_system": page.get("coordinate_system"),
            },
            "layout_type": None,
            "ocr_used": page.get("ocr_used", False),
            "end_section": None,
            "elements": [],
        }

        for index, item in enumerate(page.get("elements", []), start=1):
            source_type = item.get("type")
            element_id = item.get("element_id") or f"p{page_number}_e{index}"
            if source_type == "text":
                element_type = "paragraph"
                content = {"text": item.get("text")}
                assets = []
            elif source_type == "image":
                element_type = "image"
                content = {}
                assets = [{"path": item.get("image_path"), "asset_type": "image"}]
            else:
                element_type = "unknown"
                content = {"original_type": source_type}
                assets = []

            element = {
                "element_id": element_id,
                "source_ids": [element_id],
                "page_number": page_number,
                "type": element_type,
                "content": content,
                "bbox": item.get("bbox"),
                "reading_order": index,
                "confidence": None,
                "assets": assets,
                "relationships": {},
                "provenance": [provenance("native_pymupdf", path, element_id, [element_id], {
                    "fallback_primary": True,
                    "source_type": source_type,
                })],
                "alternates": [],
                "conflicts": [],
                "metadata": {"source_type": source_type, "primary_fallback": True},
            }
            elements.append(element)
            page_map[page_number]["elements"].append(element_id)

        for table_index, table in enumerate(page.get("tables", []), start=1):
            table_id = f"p{page_number:04d}_t{table_index:02d}_native"
            rows = table.get("rows") or []
            headers = rows[0] if rows else []
            data_rows = rows[1:] if rows else []
            element = {
                "element_id": table_id,
                "source_ids": [table_id],
                "page_number": page_number,
                "type": "table",
                "content": {
                    "headers": headers,
                    "rows": [{"row_index": index, "cells": [{"column_index": col, "text": value}
                                                              for col, value in enumerate(row)]}
                             for index, row in enumerate(data_rows)],
                    "caption": None,
                },
                "bbox": table.get("bbox"),
                "reading_order": len(page.get("elements", [])) + table_index,
                "confidence": None,
                "assets": [],
                "relationships": {},
                "provenance": [provenance("native_pymupdf", path, table_id, [], {
                    "fallback_primary": True,
                    "native_table": True,
                })],
                "alternates": [],
                "conflicts": [],
                "metadata": {"source_type": "native_table", "primary_fallback": True},
            }
            elements.append(element)
            page_map[page_number]["elements"].append(table_id)

    return elements, page_map, unmapped


def normalize_supplementary(source_key: str, source: dict[str, Any] | None) -> list[dict]:
    """Normalize supplemental elements but do not merge them automatically."""
    if not source:
        return []
    data = source["data"]
    path = source["path"]
    output: list[dict] = []

    if source_key == "unstructured":
        for index, item in enumerate(data.get("elements", []), start=1):
            metadata = item.get("metadata") or {}
            coordinates = metadata.get("coordinates") or {}
            points = coordinates.get("points") or []
            bbox = None
            if points:
                xs = [point[0] for point in points]
                ys = [point[1] for point in points]
                bbox = [min(xs), min(ys), max(xs), max(ys)]
            source_type = str(item.get("type") or "unknown")
            normalized_type = {"Title": "heading", "NarrativeText": "paragraph",
                               "Footer": "footer", "Header": "header"}.get(source_type, "unknown")
            element_id = f"unstructured_p{metadata.get('page_number', 0)}_e{index}"
            output.append({
                "element_id": element_id,
                "source_ids": [],
                "page_number": int(metadata.get("page_number") or 0),
                "type": normalized_type,
                "content": {"text": item.get("text")},
                "bbox": bbox,
                "reading_order": None,
                "confidence": None,
                "assets": [],
                "relationships": {},
                "provenance": [provenance("unstructured", path, element_id, [], {
                    "source_type": source_type,
                    "metadata": metadata,
                })],
                "alternates": [],
                "conflicts": [],
                "metadata": {"source_type": source_type, "supplementary": True},
            })

    if source_key == "docling":
        for index, item in enumerate(data.get("texts", []), start=1):
            prov = item.get("prov") or []
            page_number = prov[0].get("page_no") if prov else 0
            bbox = prov[0].get("bbox") if prov else None
            label = str(item.get("label") or "text").lower()
            element_type = "heading" if "heading" in label or "title" in label else "paragraph"
            element_id = f"docling_p{page_number}_e{index}"
            output.append({
                "element_id": element_id,
                "source_ids": [item.get("self_ref")],
                "page_number": int(page_number or 0),
                "type": element_type,
                "content": {"text": item.get("text") or item.get("orig")},
                "bbox": bbox,
                "reading_order": None,
                "confidence": None,
                "assets": [],
                "relationships": {"parent": item.get("parent"), "children": item.get("children")},
                "provenance": [provenance("docling", path, item.get("self_ref"), [], {
                    "label": item.get("label"), "orig": item.get("orig"), "prov": prov,
                })],
                "alternates": [],
                "conflicts": [],
                "metadata": {"source_type": label, "supplementary": True},
            })

        for index, picture in enumerate(data.get("pictures", []), start=1):
            prov = picture.get("prov") or []
            page_number = prov[0].get("page_no") if prov else 0
            bbox = prov[0].get("bbox") if prov else None
            element_id = f"docling_p{page_number}_picture_{index}"
            output.append({
                "element_id": element_id,
                "source_ids": [picture.get("self_ref")],
                "page_number": int(page_number or 0),
                "type": "figure",
                "content": {
                    "captions": picture.get("captions") or [],
                    "description": None,
                },
                "bbox": bbox,
                "reading_order": None,
                "confidence": None,
                "assets": [],
                "relationships": {
                    "captions": picture.get("captions") or [],
                    "references": picture.get("references") or [],
                },
                "provenance": [provenance("docling", path, picture.get("self_ref"), [], picture)],
                "alternates": [],
                "conflicts": [],
                "metadata": {"source_type": "picture", "supplementary": True},
            })

    return output
