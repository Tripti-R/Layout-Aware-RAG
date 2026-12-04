"""Reconstruct page reading order from layout-array and geometry evidence."""
from __future__ import annotations

from typing import Iterable
from app.normalization.text import join_fragmented_words


def _bbox_union(first: dict, second: dict) -> list | None:
    first_bbox = first.get("bbox") or []
    second_bbox = second.get("bbox") or []
    if len(first_bbox) != 4 or len(second_bbox) != 4:
        return first.get("bbox") or second.get("bbox")
    return [
        min(first_bbox[0], second_bbox[0]),
        min(first_bbox[1], second_bbox[1]),
        max(first_bbox[2], second_bbox[2]),
        max(first_bbox[3], second_bbox[3]),
    ]


def _merge_continuous_paragraphs(elements: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for element in elements:
        if not merged:
            merged.append(element)
            continue

        previous = merged[-1]
        previous_type = previous.get("type")
        current_type = element.get("type")
        if previous_type not in {"paragraph", "affiliation"} or current_type not in {"paragraph", "affiliation"}:
            merged.append(element)
            continue

        previous_text = str(previous.get("content", {}).get("text") or "").strip()
        current_text = str(element.get("content", {}).get("text") or "").strip()
        previous_bbox = previous.get("bbox") or []
        current_bbox = element.get("bbox") or []
        vertical_gap = (
            current_bbox[1] - previous_bbox[3]
            if len(previous_bbox) == 4 and len(current_bbox) == 4
            else 999
        )

        continues = (
            previous_text
            and current_text
            and previous_text[-1] not in ".!?:"
            and (vertical_gap <= 25 or current_text[:1].islower())
        )
        if not continues:
            merged.append(element)
            continue

        combined = dict(previous)
        combined["content"] = dict(previous.get("content") or {})
        combined["content"]["text"] = join_fragmented_words(previous_text, current_text)
        combined["bbox"] = _bbox_union(previous, element)
        combined["source_ids"] = list(dict.fromkeys(
            (previous.get("source_ids") or []) + (element.get("source_ids") or [])
        ))
        combined["provenance"] = list(previous.get("provenance") or []) + list(element.get("provenance") or [])
        combined["metadata"] = dict(previous.get("metadata") or {})
        merged[-1] = combined

    return merged


def reconstruct_reading_order(elements: Iterable[dict], page_map: dict[int, dict]) -> tuple[list[dict], list[dict]]:
    elements_by_page: dict[int, list[dict]] = {}
    uncertain: list[dict] = []

    for element in elements:
        page_number = int(element.get("page_number") or 0)
        elements_by_page.setdefault(page_number, []).append(element)

    ordered: list[dict] = []

    for page_number in sorted(page_map):
        page_elements = elements_by_page.get(page_number, [])
        layout_ids = page_map[page_number].get("elements", [])
        layout_position = {element_id: index for index, element_id in enumerate(layout_ids)}

        def sort_key(element: dict) -> tuple:
            element_id = element.get("element_id")
            if element_id in layout_position:
                return (0, layout_position[element_id])
            bbox = element.get("bbox") or [0, 0, 0, 0]
            return (1, bbox[1] if len(bbox) > 1 else 0, bbox[0] if bbox else 0)

        page_sorted = sorted(page_elements, key=sort_key)
        width = page_map[page_number].get("width") or 612
        mid = width / 2
        left: list[dict] = []
        right: list[dict] = []
        full_width: list[dict] = []
        for element in page_sorted:
            bbox = element.get("bbox") or [0, 0, 0, 0]
            element_width = bbox[2] - bbox[0] if len(bbox) == 4 else 0
            center_x = (bbox[0] + bbox[2]) / 2 if len(bbox) == 4 else mid
            if element_width >= width * 0.60:
                full_width.append(element)
            elif center_x < mid:
                left.append(element)
            else:
                right.append(element)
        if left and right:
            full_width.sort(key=lambda e: ((e.get("bbox") or [0, 0, 0, 0])[1], (e.get("bbox") or [0, 0, 0, 0])[0]))
            left.sort(key=lambda e: ((e.get("bbox") or [0, 0, 0, 0])[1], (e.get("bbox") or [0, 0, 0, 0])[0]))
            right.sort(key=lambda e: ((e.get("bbox") or [0, 0, 0, 0])[1], (e.get("bbox") or [0, 0, 0, 0])[0]))
            page_sorted = full_width + left + right

        page_sorted = _merge_continuous_paragraphs(page_sorted)

        if not page_map[page_number].get("layout_type"):
            uncertain.append({
                "page_number": page_number,
                "warning": "Reading order is uncertain because layout_type is unavailable.",
            })

        for reading_order, element in enumerate(page_sorted, start=1):
            element = dict(element)
            element["reading_order"] = reading_order
            element.setdefault("metadata", {})
            if not page_sorted:
                element["metadata"]["reading_order_uncertain"] = True
            ordered.append(element)

    for page_number in sorted(set(elements_by_page) - set(page_map)):
        page_sorted = sorted(
            elements_by_page[page_number],
            key=lambda element: (
                (element.get("bbox") or [0, 0, 0, 0])[1],
                (element.get("bbox") or [0, 0, 0, 0])[0],
            ),
        )
        uncertain.append({
            "page_number": page_number,
            "warning": "Page has elements but no primary page layout record.",
        })
        for reading_order, element in enumerate(page_sorted, start=1):
            element = dict(element)
            element["reading_order"] = reading_order
            element.setdefault("metadata", {})["reading_order_uncertain"] = True
            ordered.append(element)

    return ordered, uncertain
