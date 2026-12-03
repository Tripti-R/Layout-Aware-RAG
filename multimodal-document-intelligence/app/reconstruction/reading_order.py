"""Reconstruct page reading order from layout-array and geometry evidence."""
from __future__ import annotations

from typing import Iterable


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
