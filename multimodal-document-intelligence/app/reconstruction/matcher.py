"""Deterministic matching and conservative deduplication."""
from __future__ import annotations

from difflib import SequenceMatcher
from typing import Iterable


def normalize_text(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def bbox_overlap_ratio(left: list | None, right: list | None) -> float:
    if not left or not right or len(left) != 4 or len(right) != 4:
        return 0.0
    ix0, iy0 = max(left[0], right[0]), max(left[1], right[1])
    ix1, iy1 = min(left[2], right[2]), min(left[3], right[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    intersection = (ix1 - ix0) * (iy1 - iy0)
    left_area = max((left[2] - left[0]) * (left[3] - left[1]), 0)
    right_area = max((right[2] - right[0]) * (right[3] - right[1]), 0)
    smaller = min(left_area, right_area)
    return intersection / smaller if smaller else 0.0


def text_similarity(left: str | None, right: str | None) -> float:
    left = normalize_text(left)
    right = normalize_text(right)
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def element_text(element: dict) -> str:
    content = element.get("content") or {}
    if isinstance(content.get("text"), str):
        return content["text"]
    if isinstance(content.get("caption"), str):
        return content["caption"]
    return ""


def exact_source_match(primary: dict, candidate: dict) -> bool:
    primary_ids = set(primary.get("source_ids") or [])
    candidate_ids = set(candidate.get("source_ids") or [])
    if primary_ids and candidate_ids:
        return bool(primary_ids & candidate_ids)

    for provenance in primary.get("provenance", []):
        primary_original = provenance.get("original_element_id")
        if primary_original and provenance.get("source") != "layout":
            candidate_ids = set(candidate.get("source_ids") or [])
            if primary_original in candidate_ids:
                return True
    return False


def merge_candidate(primary: dict, candidate: dict, *, similarity_threshold: float,
                    bbox_threshold: float) -> tuple[bool, str]:
    if primary.get("page_number") != candidate.get("page_number"):
        return False, "page_mismatch"

    if exact_source_match(primary, candidate):
        return True, "exact_source_id"

    if primary.get("type") != candidate.get("type"):
        if not ({primary.get("type"), candidate.get("type")} <= {"paragraph", "heading"}):
            return False, "type_mismatch"

    overlap = bbox_overlap_ratio(primary.get("bbox"), candidate.get("bbox"))
    if overlap >= bbox_threshold:
        left_text = element_text(primary)
        right_text = element_text(candidate)
        if not left_text or not right_text:
            return True, "bbox_match"
        similarity = text_similarity(left_text, right_text)
        if similarity >= similarity_threshold:
            return True, "bbox_text_match"

    return False, "no_match"


def match_and_deduplicate(primary: Iterable[dict], candidates: Iterable[dict],
                          *, text_similarity_threshold: float = 0.88,
                          bbox_overlap_threshold: float = 0.80) -> tuple[list[dict], int, list[dict]]:
    """Conservatively merge supplementals into primary only with strong evidence."""
    output = [dict(element) for element in primary]
    unmatched: list[dict] = []
    duplicates = 0

    for candidate in candidates:
        match_index = None
        reason = ""
        if candidate.get("metadata", {}).get("fallback_only"):
            search_primary = output
        else:
            search_primary = output

        for index, primary in enumerate(search_primary):
            matched, match_reason = merge_candidate(
                primary,
                candidate,
                similarity_threshold=text_similarity_threshold,
                bbox_threshold=bbox_overlap_threshold,
            )
            if matched:
                match_index = index
                reason = match_reason
                break

        if match_index is None:
            unmatched.append(candidate)
            continue

        duplicates += 1
        target = output[match_index]
        candidate_text = element_text(candidate)
        target_text = element_text(target)

        if candidate_text and candidate_text != target_text:
            target["alternates"].append({
                "source": next((p.get("source") for p in candidate.get("provenance", [])), "supplementary"),
                "element_id": candidate.get("element_id"),
                "field": "text",
                "value": candidate_text,
            })
            target["conflicts"].append({
                "field": "text",
                "preferred_source": next((p.get("source") for p in target.get("provenance", [])), "layout"),
                "preferred_value": target_text,
                "alternate_source": next((p.get("source") for p in candidate.get("provenance", [])), "supplementary"),
                "alternate_value": candidate_text,
                "match_reason": reason,
            })

        target["source_ids"] = list(dict.fromkeys(target.get("source_ids", []) + candidate.get("source_ids", [])))
        target["provenance"].extend(candidate.get("provenance", []))

    return output, duplicates, unmatched
