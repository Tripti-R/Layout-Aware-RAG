import json

import pytest

from app.layout.layout_analyzer import analyze_document
from app.normalization.compose import compose
from app.parsers.pdf_native import process_pdf
from app.storage.vector_index import build_index, search
from app.udom.validator import validate_file


@pytest.fixture()
def processed(sample_pdf, pipeline_env):
    out = pipeline_env / "processed"
    native = process_pdf(sample_pdf, output_dir=out, dpi=100)
    layout = analyze_document(native, output_path=out / "layout.json")
    return {"native": native, "layout": layout, "pdf": sample_pdf, "root": pipeline_env}


def _layout(processed):
    return json.loads(processed["layout"].read_text(encoding="utf-8"))


def _elements(layout, page_no):
    return layout["pages"][page_no - 1]["elements"]


def test_running_header_footer_flagged_as_furniture(processed):
    layout = _layout(processed)
    furniture = [e["text"] for p in layout["pages"][:3] for e in p["elements"] if e["type"] == "page_furniture"]
    assert any("Journal of Test Documents" in t for t in furniture)
    assert any(t.startswith("Page ") for t in furniture)
    body = " ".join(e.get("text", "") for p in layout["pages"] for e in p["elements"] if e["type"] != "page_furniture")
    assert "Journal of Test Documents" not in body


def test_two_column_reading_order(processed):
    page1 = _layout(processed)["pages"][0]
    assert page1["layout_type"] == "two_column"
    texts = [e["text"] for e in page1["elements"] if e.get("text", "").startswith(("LEFTCOL", "RIGHTCOL"))]
    sides = [t.split()[0] for t in texts]
    assert sides == ["LEFTCOL"] * 3 + ["RIGHTCOL"] * 3, sides


def test_section_carried_across_pages(processed):
    layout = _layout(processed)
    table_intro = next(e for e in _elements(layout, 2) if e.get("text", "").startswith("TABLEINTRO"))
    assert table_intro["section"] == "2. Results"
    assert layout["pages"][1]["layout_type"] == "single_column"


def test_native_table_with_caption(processed):
    tables = [e for e in _elements(_layout(processed), 2) if e["type"] == "table"]
    assert len(tables) == 1
    table = tables[0]
    assert [c["name"] for c in table["columns"]] == ["Model", "Accuracy", "Precision", "Recall"]
    assert len(table["rows"]) == 3
    assert table["rows"][1]["cells"][0]["text"] == "Gradient Boosting"
    assert table["caption"].startswith("Table 1")
    # cell text must not be duplicated as loose paragraphs
    loose = [e for e in _elements(_layout(processed), 2) if e.get("text") in {"0.93", "Gradient Boosting"}]
    assert not loose


def test_mission_overview_is_never_classified_as_author():
    from app.layout.layout_analyzer import classify_block

    block = {
        "element_id": "p1_h",
        "text": "Mission Overview",
        "bbox": [45, 370, 180, 382],
        "lines": [],
    }

    assert classify_block(block, 10.0, 792, 612, 1, [{"_classification": "paragraph"}]) == "section_heading"


def test_adjacent_native_lines_merge_into_one_text_block():
    from app.layout.layout_analyzer import merge_adjacent_text_blocks

    blocks = [
        {
            "element_id": "p1_e1",
            "text": "NASA’s Mars Science Laboratory mission set",
            "bbox": [45.36, 170.22, 241.40, 182.04],
            "lines": [],
        },
        {
            "element_id": "p1_e2",
            "text": "down a large, mobile laboratory",
            "bbox": [45.36, 185.72, 237.11, 197.54],
            "lines": [],
        },
        {
            "element_id": "p1_e3",
            "text": "Curiosity — at Gale Crater.",
            "bbox": [45.36, 201.22, 229.86, 213.04],
            "lines": [],
        },
        {
            "element_id": "p1_e4",
            "text": "A separate paragraph starts here.",
            "bbox": [45.36, 230.22, 229.86, 242.04],
            "lines": [],
        },
    ]

    merged = merge_adjacent_text_blocks(blocks, 612, 10.0)

    assert len(merged) == 2
    assert merged[0]["text"] == (
        "NASA’s Mars Science Laboratory mission set "
        "down a large, mobile laboratory Curiosity — at Gale Crater."
    )
    assert merged[0]["source_block_ids"] == ["p1_e1", "p1_e2", "p1_e3"]


def test_full_stop_keeps_following_sentence_in_separate_block():
    from app.layout.layout_analyzer import merge_adjacent_text_blocks

    blocks = [
        {
            "element_id": "p1_e1",
            "text": "The rover landed in Gale Crater.",
            "bbox": [45, 100, 240, 112],
            "lines": [],
        },
        {
            "element_id": "p1_e2",
            "text": "It began a primary mission.",
            "bbox": [45, 116, 240, 128],
            "lines": [],
        },
    ]

    merged = merge_adjacent_text_blocks(blocks, 612, 10.0)

    assert len(merged) == 2
    assert merged[0]["text"] == "The rover landed in Gale Crater."
    assert merged[1]["text"] == "It began a primary mission."


def test_hybrid_output_preserves_sentence_metadata():
    from app.layout.layout_analyzer import split_sentence_boundaries

    text = (
        "NASA's rover landed in Gale Crater. "
        "Within eight months, it met its objective."
    )

    assert split_sentence_boundaries(text) == [
        "NASA's rover landed in Gale Crater.",
        "Within eight months, it met its objective.",
    ]


def test_project_payload_is_not_emitted_by_default(processed):
    from app.layout.semantic_grouper import group_document

    root = processed["root"]
    semantic = group_document(processed["layout"], output_path=root / "semantic.json")
    data = json.loads(semantic.read_text(encoding="utf-8"))

    assert all("projects" not in page for page in data["pages"])


def test_hyphenation_normalization_preserves_legitimate_compounds():
    from app.normalization.text import normalize_extracted_text

    assert normalize_extracted_text("environ-\nment") == "environment"
    assert normalize_extracted_text("X-\nray") == "X-ray"
    assert normalize_extracted_text("Rocker-bogie suspension") == "Rocker-bogie suspension"
    assert normalize_extracted_text("environ\u00adment") == "environment"
    assert normalize_extracted_text("Sta\u200btion") == "Station"
    assert normalize_extracted_text("steer it self") == "steer itself"
    assert normalize_extracted_text("fol lowed") == "followed"
    assert normalize_extracted_text("Landing. measurements") == "Landing. Measurements"
    assert normalize_extracted_text("20 ki lometers") == "20 kilometers"
    assert normalize_extracted_text("Curi osity") == "Curiosity"
    assert normalize_extracted_text("as tronaut") == "astronaut"
    assert normalize_extracted_text("character izes") == "characterizes"
    from app.normalization.text import join_fragmented_words
    assert join_fragmented_words("environment and environ", "ment of Mars") == "environment and environment of Mars"
    assert join_fragmented_words("Mission set", "down") == "Mission set down"


def test_chunk_overlap_preserves_traceable_metadata():
    from app.normalization.chunker import build_chunks

    blocks = [
        {
            "type": "paragraph",
            "text": "A" * 700 + ". " + "B" * 700,
            "page": 1,
            "bbox": [0, 0, 100, 20],
            "section": "Results",
            "element_ids": ["p1"],
        }
    ]
    chunks = build_chunks(blocks, "doc1", "Test document", max_chars=500, overlap_chars=50)

    assert len(chunks) >= 2
    assert all(chunk["document_id"] == "doc1" for chunk in chunks)
    assert all(chunk["section"] == "Results" for chunk in chunks)
    assert all(chunk["element_ids"] == ["p1"] for chunk in chunks)


def test_text_only_chunks_exclude_figures():
    from app.normalization.chunker import build_text_chunks

    blocks = [
        {
            "type": "paragraph",
            "text": "A text paragraph.",
            "page": 1,
            "bbox": [0, 0, 100, 20],
            "section": "Introduction",
            "element_ids": ["p1"],
            "sentences": ["A text paragraph."],
        },
        {
            "type": "figure",
            "text": "[Figure, page 1, photo] A rover image.",
            "page": 1,
            "bbox": [0, 20, 100, 100],
            "section": "Introduction",
            "element_ids": ["f1"],
        },
    ]

    chunks = build_text_chunks(blocks, "doc1", "Test document")

    assert len(chunks) == 1
    assert chunks[0]["chunk_type"] == "text"
    assert "rover image" not in chunks[0]["text"]
    assert chunks[0]["sentences"] == ["A text paragraph."]


def test_bullets_become_list_items(processed):
    items = [e for e in _elements(_layout(processed), 3) if e["type"] == "list_item"]
    assert [i["text"] for i in items] == [
        "Offer longer contracts to month to month customers",
        "Reduce support wait times for at risk accounts",
    ]


def test_vector_chart_and_embedded_image_become_figures(processed):
    layout = _layout(processed)
    fig_p2 = [e for e in _elements(layout, 2) if e["type"] == "figure"]
    fig_p3 = [e for e in _elements(layout, 3) if e["type"] == "figure"]
    assert len(fig_p2) == 1 and fig_p2[0]["figure_source"] == "vector_graphics"
    assert len(fig_p3) == 1 and fig_p3[0]["figure_source"] == "embedded_image"
    caption = next(e for e in _elements(layout, 2) if e["type"] == "figure_caption")
    assert fig_p2[0]["caption_element_id"] == caption["element_id"]
    assert 0.0 <= fig_p2[0]["caption_match_confidence"] <= 1.0


def test_scanned_page_is_ocrd(processed):
    native = json.loads(processed["native"].read_text(encoding="utf-8"))
    page4 = native["pages"][3]
    if not page4["ocr_used"]:
        pytest.skip("Tesseract OCR not available")
    layout = _layout(processed)
    text = " ".join(e.get("text", "") for e in _elements(layout, 4)).lower()
    assert "scanned" in text and "future work" in text


def test_validator_passes_with_tables_and_figures(processed):
    from app.layout.semantic_grouper import group_document
    root = processed["root"]
    semantic = group_document(processed["layout"], output_path=root / "semantic.json")
    report = validate_file(semantic, output_path=root / "validation.json")
    assert report["validation"]["status"] == "passed", report["errors"]


def test_unified_document_and_retrieval(processed):
    md_path, blocks_path = compose(processed["layout"], processed["pdf"])
    unified = md_path.read_text(encoding="utf-8")
    assert "| Model | Accuracy | Precision | Recall |" in unified
    assert "[Figure, page 2, chart]" in unified
    assert "Journal of Test Documents" not in unified
    assert unified.count("Figure 1. Accuracy by model") == 1      # caption merged into the figure block
    assert "service. Telecom operators" in unified                 # hard line-wraps joined
    assert "- Offer longer contracts" in unified                   # list markers kept

    blocks = json.loads(blocks_path.read_text(encoding="utf-8"))
    assert all(b["page"] >= 1 and b["element_ids"] for b in blocks)

    build_index("sample_doc", blocks_path)

    top = search("sample_doc", "Gradient Boosting 0.93 0.92 0.90", k=3)
    assert top[0]["chunk_type"] == "table"
    assert top[0]["page_start"] == 2 and top[0]["boxes"]

    fig = search("sample_doc", "bar chart of model accuracy", k=3, chunk_type="figure")
    assert fig and fig[0]["page_start"] == 2

    text_hit = search("sample_doc", "SHAP feature importance contract type", k=1)[0]
    assert text_hit["page_start"] == 3
    assert text_hit["text"].startswith("Customer Churn Prediction Study")  # title + section header


def test_index_rejects_model_mismatch(processed, monkeypatch):
    _, blocks_path = compose(processed["layout"], processed["pdf"])
    build_index("sample_doc", blocks_path)
    from app.core import config
    monkeypatch.setattr(config.settings, "embedding_model", "some-other-model")
    with pytest.raises(ValueError):
        search("sample_doc", "anything")


def test_eval_script_reports_hits(processed):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "eval_retrieval", Path(__file__).resolve().parents[1] / "scripts" / "eval_retrieval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    _, blocks_path = compose(processed["layout"], processed["pdf"])
    build_index("sample_doc", blocks_path)
    report = module.evaluate("sample_doc", [
        {"question": "Gradient Boosting 0.93 0.92 0.90", "page": 2, "type": "table"},
        {"question": "SHAP feature importance contract type", "page": 3, "type": "text"},
        {"question": "question that points at the wrong page", "page": 4, "type": "text"},
    ], k=3)
    assert report["summary"]["table"]["hit@1"] == 1.0
    assert report["summary"]["text"]["n"] == 2
    assert len(report["misses"]) <= 1
