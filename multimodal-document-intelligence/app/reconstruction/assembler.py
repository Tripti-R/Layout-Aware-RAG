"""Assemble normalized elements into the canonical document object."""
from __future__ import annotations

import re
from typing import Any


def infer_heading_level(title: str) -> int:
    match = re.match(r"^(\d+(?:\.\d+)*)", str(title).strip())
    if not match:
        return 1
    return max(1, match.group(1).count(".") + 1)


def build_sections(document_id: str, pages: list[dict], elements: list[dict]) -> list[dict]:
    headings = [
        element for element in elements
        if element["type"] == "heading"
    ]
    sections: list[dict] = []
    stack: list[str] = []

    for index, heading in enumerate(headings, start=1):
        title = heading.get("content", {}).get("text") or ""
        level = infer_heading_level(title)
        section_id = f"sec_{index:04d}"

        while stack:
            parent_level = next((section["level"] for section in sections if section["section_id"] == stack[-1]), 1)
            if parent_level < level:
                break
            stack.pop()

        parent_id = stack[-1] if stack and level > 1 else None

        associated = []
        heading_page = heading["page_number"]
        for element in elements:
            if element["page_number"] < heading_page:
                continue
            if element["page_number"] > heading_page:
                break
            if element["element_id"] == heading["element_id"]:
                continue
            if element.get("metadata", {}).get("section") == title:
                associated.append(element["element_id"])

        section = {
            "section_id": section_id,
            "title": title,
            "level": level,
            "parent_section_id": parent_id,
            "child_section_ids": [],
            "associated_element_ids": associated,
            "page_range": [heading_page, heading_page],
        }
        if parent_id:
            for parent in sections:
                if parent["section_id"] == parent_id:
                    parent["child_section_ids"].append(section_id)
                    break

        heading.setdefault("relationships", {})["section_id"] = section_id
        sections.append(section)
        stack.append(section_id)

    for section in sections:
        title = section["title"]
        section_elements = [
            element for element in elements
            if element.get("metadata", {}).get("section") == title
            or section["section_id"] in element.get("relationships", {}).values()
        ]
        if section_elements:
            page_numbers = [element["page_number"] for element in section_elements]
            section["page_range"] = [min(page_numbers), max(page_numbers)]

    return sections


def assemble_document(document_id: str, document_sources: dict[str, Any],
                      page_map: dict[int, dict], elements: list[dict],
                      unmapped: list[dict], sections: list[dict] | None = None,
                      reading_warnings: list[dict] | None = None) -> dict:
    primary = document_sources.get("native_layout") or document_sources.get("layout")
    native = document_sources.get("native")
    source_data = primary["data"] if primary else (native["data"] if native else {})

    filename = source_data.get("source", {}).get("filename")
    if not filename:
        for key in ("docling", "unstructured"):
            source = document_sources.get(key)
            if source:
                source_data2 = source["data"]
                filename = (source_data2.get("origin", {}).get("filename")
                            or source_data2.get("source", {}).get("filename")
                            or filename)

    page_count = source_data.get("page_count")
    if not page_count:
        page_count = len(page_map)

    pages = []
    for page_number in sorted(page_map):
        page = page_map[page_number]
        page_elements = [
            element for element in elements
            if element["page_number"] == page_number
        ]
        pages.append({
            "page_number": page_number,
            "dimensions": page["dimensions"],
            "layout_type": page.get("layout_type"),
            "ocr_used": page.get("ocr_used", False),
            "elements": page_elements,
        })

    for missing_page in range(1, int(page_count or 0) + 1):
        if missing_page not in page_map:
            pages.append({
                "page_number": missing_page,
                "dimensions": {},
                "layout_type": None,
                "ocr_used": False,
                "elements": [],
                "warnings": ["This page was not present in the primary layout source."],
            })
    pages.sort(key=lambda page: page["page_number"])

    assets = []
    relationships = []
    for element in elements:
        for asset in element.get("assets", []):
            assets.append({
                "element_id": element["element_id"],
                "page_number": element["page_number"],
                **asset,
            })

        caption_id = element.get("relationships", {}).get("caption_element_id")
        if caption_id:
            relationships.append({
                "type": "figure_caption",
                "source_element_id": element["element_id"],
                "target_element_id": caption_id,
                "page_number": element["page_number"],
            })

    sources_used = [
        {
            "tool": key,
            "path": source["path"],
        }
        for key, source in document_sources.items()
        if key not in {"native_layout"} or source
    ]

    if sections is None:
        sections = build_sections(document_id, pages, elements)

    metadata = source_data.get("metadata", {})

    statistics = {
        "page_count": len(pages),
        "element_count": len(elements),
        "text_elements": sum(element["type"] in {"heading", "paragraph", "list", "list_item", "caption", "footnote"}
                             for element in elements),
        "figure_elements": sum(element["type"] in {"figure", "image"} for element in elements),
        "table_elements": sum(element["type"] == "table" for element in elements),
        "section_count": len(sections),
        "asset_count": len(assets),
        "unmapped_element_count": len(unmapped),
        "conflict_count": sum(len(element.get("conflicts", [])) for element in elements),
    }

    canonical = {
        "schema_version": "1.0",
        "document": {
            "document_id": document_id,
            "filename": filename,
            "page_count": page_count,
            "metadata": metadata,
        },
        "processing": {
            "sources_used": sources_used,
            "warnings": list(reading_warnings or []),
            "statistics": statistics,
        },
        "pages": pages,
        "sections": sections,
        "assets": assets,
        "relationships": relationships,
        "unmapped_elements": unmapped,
    }
    return canonical
