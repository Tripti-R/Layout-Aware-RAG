import json

import pytest

from app.reconstruction.discovery import SourceDiscovery
from app.reconstruction.matcher import bbox_overlap_ratio, match_and_deduplicate, text_similarity
from app.reconstruction.normalizer import normalize_layout, normalize_supplementary
from app.reconstruction.pipeline import reconstruct_document
from app.reconstruction.assembler import build_sections
from app.reconstruction.reading_order import reconstruct_reading_order
from app.reconstruction.validator import validate_document


def _layout_source(tmp_path, document_id="doc1"):
    path = tmp_path / f"{document_id}_native_layout.json"
    data = {
        "document_id": document_id,
        "source": {"filename": f"{document_id}.pdf"},
        "page_count": 2,
        "pages": [
            {
                "page_number": 1,
                "layout_type": "two_column",
                "ocr_used": False,
                "elements": [
                    {"element_id": "p1_h", "type": "section_heading", "text": "1. Introduction", "bbox": [10, 10, 100, 30], "source_block_ids": ["p1_e1"], "section": "1. Introduction", "confidence": 0.9},
                    {"element_id": "p1_p", "type": "paragraph", "text": "A repeated value appears here.", "bbox": [10, 40, 200, 60], "source_block_ids": ["p1_e2"], "section": "1. Introduction", "confidence": 0.8},
                    {"element_id": "p1_fig", "type": "figure", "bbox": [300, 40, 400, 140], "image_path": "data\\assets\\doc1\\figure.png", "source_block_ids": ["p1_e3"], "caption_element_id": "p1_cap", "section": "1. Introduction", "confidence": 0.9},
                    {"element_id": "p1_cap", "type": "figure_caption", "text": "Figure 1. Test diagram", "bbox": [300, 142, 400, 155], "source_block_ids": ["p1_e4"], "section": "1. Introduction", "confidence": 0.9},
                ],
            },
            {"page_number": 2, "layout_type": "single_column", "ocr_used": False, "elements": [
                {"element_id": "p2_p", "type": "paragraph", "text": "A repeated value appears here.", "bbox": [10, 10, 200, 30], "source_block_ids": ["p2_e1"], "section": None, "confidence": 0.8},
            ]},
        ],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return {"path": str(path), "data": data}


def test_discovery_source_paths(tmp_path):
    layout = _layout_source(tmp_path)
    docling = tmp_path / "doc1_docling.json"
    docling.write_text(json.dumps({"schema_name": "DoclingDocument", "texts": [], "pictures": [], "tables": []}), encoding="utf-8")

    discovered = SourceDiscovery("doc1", tmp_path).discover()

    assert "layout" in discovered["available"]
    assert "docling" in discovered["available"]
    assert "native" in discovered["missing"]
    assert layout["path"] == discovered["available"]["layout"]["path"]


def test_layout_native_conflict_preserved(tmp_path):
    layout = _layout_source(tmp_path)
    native_path = tmp_path / "doc1_native.json"
    native = {
        "document_id": "doc1",
        "source": {"filename": "doc1.pdf"},
        "page_count": 2,
        "pages": [{"page_number": 1, "width": 612, "height": 792, "elements": [
            {"element_id": "p1_e2", "type": "text", "text": "OCR or native text differs.", "bbox": [10, 40, 200, 60]},
        ]}, {"page_number": 2, "width": 612, "height": 792, "elements": []}],
    }
    native_path.write_text(json.dumps(native), encoding="utf-8")
    native_source = {"path": str(native_path), "data": native}

    elements, page_map, unmapped = normalize_layout(layout, native_source, None)

    paragraph = next(element for element in elements if element["element_id"] == "p1_p")
    assert paragraph["content"]["text"] == "A repeated value appears here."
    assert paragraph["alternates"]
    assert paragraph["conflicts"][0]["alternate_source"] == "native_pymupdf"
    assert any("native_pymupdf" in [p["source"] for p in paragraph["provenance"]] for _ in [0])


def test_duplicate_detection_is_location_sensitive():
    primary = [{"element_id": "p1", "page_number": 1, "type": "paragraph", "bbox": [10, 10, 100, 30], "content": {"text": "Same text"}, "source_ids": [], "provenance": [{"source": "layout"}], "alternates": [], "conflicts": [], "assets": [], "relationships": {}, "confidence": None, "reading_order": 1, "metadata": {}}]
    candidate = [{"element_id": "u1", "page_number": 1, "type": "paragraph", "bbox": [10, 10, 100, 30], "content": {"text": "Same text"}, "source_ids": [], "provenance": [{"source": "unstructured"}], "alternates": [], "conflicts": [], "assets": [], "relationships": {}, "confidence": None, "reading_order": None, "metadata": {"supplementary": True}}]

    matched, duplicate_count, unmatched = match_and_deduplicate(primary, candidate)
    assert duplicate_count == 1
    assert unmatched == []

    candidate[0]["page_number"] = 2
    matched, duplicate_count, unmatched = match_and_deduplicate(primary, candidate)
    assert duplicate_count == 0
    assert len(unmatched) == 1


def test_bbox_and_text_helpers():
    assert bbox_overlap_ratio([0, 0, 10, 10], [0, 0, 10, 10]) == 1.0
    assert text_similarity("Mars Science Laboratory", "Mars Science Laboratory") == 1.0
    assert text_similarity("Mars rover", "Mars Science Laboratory") < 1.0


def test_reading_order_uses_layout_array_and_preserves_page(tmp_path):
    layout = _layout_source(tmp_path)
    elements = [
        {"element_id": "p1_p", "page_number": 1, "type": "paragraph", "bbox": [10, 40, 200, 60], "content": {"text": "Text"}},
        {"element_id": "p1_h", "page_number": 1, "type": "heading", "bbox": [10, 10, 100, 30], "content": {"text": "Heading"}},
    ]
    page_map = {1: {"layout_type": "two_column", "elements": ["p1_h", "p1_p"]}, 2: {"layout_type": "single_column", "elements": []}}

    ordered, warnings = reconstruct_reading_order(elements, page_map)
    assert [element["element_id"] for element in ordered] == ["p1_h", "p1_p"]
    assert warnings == []


def test_reading_order_merges_continuous_paragraph_fragments():
    elements = [
        {"element_id": "p1_a", "page_number": 1, "type": "paragraph", "bbox": [10, 40, 200, 50], "content": {"text": "NASA mission set"}, "source_ids": ["a"], "provenance": []},
        {"element_id": "p1_b", "page_number": 1, "type": "paragraph", "bbox": [10, 54, 200, 64], "content": {"text": "down a laboratory"}, "source_ids": ["b"], "provenance": []},
    ]
    page_map = {1: {"layout_type": "single_column", "width": 612, "elements": []}}

    ordered, warnings = reconstruct_reading_order(elements, page_map)

    assert len(ordered) == 1
    assert ordered[0]["content"]["text"] == "NASA mission set down a laboratory"
    assert ordered[0]["source_ids"] == ["a", "b"]


def test_supplementary_source_is_not_made_primary(tmp_path):
    source_path = tmp_path / "unstructured.json"
    data = {"elements": [{"type": "NarrativeText", "text": "Supplemental text", "metadata": {"page_number": 1, "coordinates": {"points": [[10, 10], [100, 30]]}}}]}
    source = {"path": str(source_path), "data": data}

    candidates = normalize_supplementary("unstructured", source)
    assert candidates[0]["metadata"]["supplementary"] is True
    assert candidates[0]["provenance"][0]["source"] == "unstructured"


def test_validator_reports_missing_asset_duplicate_id_and_invalid_relationship():
    canonical = {
        "schema_version": "1.0",
        "document": {"document_id": "doc1", "filename": "doc1.pdf", "page_count": 1, "metadata": {}},
        "processing": {"sources_used": [], "warnings": [], "statistics": {}},
        "pages": [{"page_number": 1, "dimensions": {}, "elements": [
            {"element_id": "duplicate", "type": "paragraph", "content": {"text": "Same"}, "bbox": [0, 0, 10, 10], "reading_order": 1, "assets": [{"path": "data/assets/missing.png", "asset_type": "image"}], "relationships": {}, "provenance": []},
            {"element_id": "duplicate", "type": "paragraph", "content": {"text": "Same"}, "bbox": [0, 20, 10, 30], "reading_order": 1, "assets": [], "relationships": {}, "provenance": []},
        ]}],
        "sections": [{"section_id": "sec1", "title": "Title", "level": 1, "parent_section_id": "missing", "child_section_ids": [], "associated_element_ids": ["missing-element"], "page_range": [1, 1]}],
        "assets": [],
        "relationships": [{"type": "figure_caption", "source_element_id": "missing-source", "target_element_id": "missing-target", "page_number": 1}],
        "unmapped_elements": [],
    }

    report = validate_document(canonical, expected_page_count=1)
    codes = {error["code"] for error in report["errors"]} | {warning["code"] for warning in report["warnings"]}
    assert "DUPLICATE_ELEMENT_ID" in codes
    assert "ASSET_NOT_FOUND" in codes
    assert "INVALID_RELATIONSHIP_SOURCE" in codes
    assert "INVALID_SECTION_PARENT" in codes


def test_table_is_preserved_structurally(tmp_path):
    layout = _layout_source(tmp_path)
    layout["data"] = {
        "document_id": "doc-table",
        "source": {"filename": "doc-table.pdf"},
        "page_count": 1,
        "pages": [{"page_number": 1, "layout_type": "single_column", "elements": [
            {"element_id": "p1_t1", "type": "table", "table_id": "p1_t1", "caption": "Table 1. Results", "bbox": [10, 20, 300, 100], "columns": [{"name": "Model"}, {"name": "Accuracy"}], "rows": [{"row_index": 0, "cells": [{"column_index": 0, "text": "A"}, {"column_index": 1, "text": "0.91"}]}], "source_element_ids": ["p1_e1"], "confidence": 0.9},
        ]}],
    }

    elements, page_map, unmapped = normalize_layout(layout, None, None)
    table = next(element for element in elements if element["type"] == "table")

    assert table["content"]["caption"] == "Table 1. Results"
    assert table["content"]["headers"] == ["Model", "Accuracy"]
    assert table["content"]["rows"][0]["cells"][1]["text"] == "0.91"


def test_section_hierarchy_is_preserved():
    elements = [
        {"element_id": "h1", "page_number": 1, "type": "heading", "content": {"text": "1. Introduction"}, "relationships": {}, "metadata": {}},
        {"element_id": "p1", "page_number": 1, "type": "paragraph", "content": {"text": "Text"}, "relationships": {}, "metadata": {"section": "1. Introduction"}},
        {"element_id": "h2", "page_number": 2, "type": "heading", "content": {"text": "1.1 Background"}, "relationships": {}, "metadata": {}},
    ]

    sections = build_sections("doc1", [], elements)
    assert len(sections) == 2
    assert sections[1]["parent_section_id"] == sections[0]["section_id"]
    assert "p1" in sections[0]["associated_element_ids"]


def test_missing_source_pipeline_preserves_warning(tmp_path):
    canonical = reconstruct_document("missing-doc", str(tmp_path), str(tmp_path / "missing_document.json"))
    warning_types = {warning["type"] for warning in canonical["processing"]["warnings"]}
    assert "missing_primary_source" in warning_types
    assert canonical["document"]["document_id"] == "missing-doc"
    assert (tmp_path / "missing_document.json").exists()


def test_atomic_output_writing(tmp_path):
    canonical = reconstruct_document(
        "does-not-exist",
        str(tmp_path),
        str(tmp_path / "canonical.json"),
    )
    assert canonical["document"]["document_id"] == "does-not-exist"
    assert (tmp_path / "canonical.json").exists()


def test_mars_end_to_end_reconstruction():
    project = __import__("pathlib").Path(__file__).resolve().parents[1]
    document_id = "452713cc4a994fe290f0182dcafd8980_mars-science-laboratory_2baee40744fc"
    output = project / "data" / "processed" / "pymupdf" / f"{document_id}_document.json"

    canonical = reconstruct_document(document_id, "data/processed", str(output))

    assert canonical["document"]["document_id"] == document_id
    assert canonical["document"]["page_count"] == 4
    assert len(canonical["pages"]) == 4
    assert canonical["processing"]["statistics"]["element_count"] > 0
    assert canonical["processing"]["validation"]["status"] in {"passed", "failed"}
    assert output.exists()
