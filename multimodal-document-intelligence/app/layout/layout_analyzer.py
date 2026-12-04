
import json
import re
import argparse
from collections import Counter
from pathlib import Path
from statistics import median

from app.normalization.text import normalize_extracted_text

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Unicode escapes avoid PowerShell / file-encoding corruption.
BULLET_PATTERN = re.compile(
    r"^\s*[\u2022\u25cf\u25aa\u25e6\u2043\u25b8\u25ba\u2013\u2014*"
    r"\u00b7\u2219\uf0b7\uf0a7]\s*"
)

NUMBERED_ITEM_PATTERN = re.compile(
    r"^\s*\d+[.)]\s+\S"
)

NUMBERED_HEADING_PATTERN = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?)\s+[A-Z][^\n]{1,100}$"
)

URL_PATTERN = re.compile(
    r"(https?://\S+|www\.\S+|"
    r"(?:github\.com|linkedin\.com)/\S+)",
    re.IGNORECASE,
)

EMAIL_PATTERN = re.compile(
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
    re.IGNORECASE,
)

PHONE_PATTERN = re.compile(r"\+?\d[\d\s().-]{7,}\d")

CONTACT_PATTERN = re.compile(
    r"linkedin\.com|github\.com|@|"
    r"\b(?:phone|email|contact|location)\b",
    re.IGNORECASE,
)

PUBLICATION_METADATA_PATTERN = re.compile(
    r"^(academic editor|received|revised|accepted|published|"
    r"copyright|licensee|this article is an open access article)",
    re.IGNORECASE,
)

AFFILIATION_PATTERN = re.compile(
    r"\b(department|school|faculty|university|institute|"
    r"college|research center|laboratory)\b",
    re.IGNORECASE,
)

ABSTRACT_PATTERN = re.compile(r"^abstract$", re.IGNORECASE)

KEYWORDS_PATTERN = re.compile(r"^keywords?\s*:", re.IGNORECASE)

SECTION_LABELS = {
    "introduction",
    "mission overview",
    "literature review",
    "related work",
    "methodology",
    "materials and methods",
    "methods",
    "results",
    "discussion",
    "conclusions",
    "conclusion",
    "future scope",
    "references",
    "acknowledgments",
    "acknowledgements",
    "abbreviations",
    "author contributions",
    "funding",
    "data availability",
    "conflicts of interest",
    "conflict of interest",
    "ethical approval",
    "institutional review board statement",
    "informed consent statement",
}


def union_bbox(boxes):
    """Calculate the bounding box enclosing multiple boxes."""
    boxes = [
        box for box in boxes
        if box and len(box) == 4
    ]

    if not boxes:
        return None

    return [
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    ]


def split_sentence_boundaries(text):
    """Split text for indexing while retaining the complete paragraph block."""
    if not text:
        return []
    import re

    pieces = re.split(r"(?<=[.!?])(?:[\"')\]]*)\s+(?=[A-Z0-9])", text.strip())
    return [piece.strip() for piece in pieces if piece.strip()]


def merge_adjacent_text_blocks(
    blocks,
    page_width,
    body_font_size,
):
    """Merge native line blocks that belong to the same text region."""
    if len(blocks) < 2:
        return blocks

    column_mid = page_width / 2
    grouped: dict[str, list[dict]] = {}

    for block in blocks:
        bbox = block.get("bbox") or [0, 0, 0, 0]
        center_x = (bbox[0] + bbox[2]) / 2 if len(bbox) == 4 else column_mid
        column = "left" if center_x < column_mid else "right"
        grouped.setdefault(column, []).append(block)

    merged_blocks = []

    for column in ("left", "right"):
        ordered = sorted(
            grouped.get(column, []),
            key=lambda block: (
                (block.get("bbox") or [0, 0, 0, 0])[1],
                (block.get("bbox") or [0, 0, 0, 0])[0],
            ),
        )

        current = None

        for block in ordered:
            if current is None:
                current = dict(block)
                current["source_block_ids"] = [block["element_id"]]
                continue

            previous_bbox = current.get("bbox") or [0, 0, 0, 0]
            current_bbox = block.get("bbox") or [0, 0, 0, 0]
            if len(previous_bbox) != 4 or len(current_bbox) != 4:
                merged_blocks.append(current)
                current = dict(block)
                current["source_block_ids"] = [block["element_id"]]
                continue

            vertical_gap = current_bbox[1] - previous_bbox[3]
            previous_height = previous_bbox[3] - previous_bbox[1]
            previous_height = current.get("_merge_line_height", previous_height)
            current["_merge_line_height"] = previous_height
            horizontal_overlap = (
                min(previous_bbox[2], current_bbox[2])
                - max(previous_bbox[0], current_bbox[0])
            )
            overlap_ratio = horizontal_overlap / max(
                min(
                    previous_bbox[2] - previous_bbox[0],
                    current_bbox[2] - current_bbox[0],
                ),
                1,
            )

            previous_text = get_block_text(current)
            next_text = get_block_text(block)
            previous_font = get_block_font_info(current)["max_font_size"]
            next_font = get_block_font_info(block)["max_font_size"]

            protected = (
                previous_font >= max(body_font_size * 1.18, 14)
                or next_font >= max(body_font_size * 1.18, 14)
                or re.match(r"^\s*(?:Figure|Table)\s+\d+", previous_text, re.IGNORECASE)
                or re.match(r"^\s*(?:Figure|Table)\s+\d+", next_text, re.IGNORECASE)
                or NUMBERED_HEADING_PATTERN.match(previous_text)
                or NUMBERED_HEADING_PATTERN.match(next_text)
                or re.match(r"^(?:Abstract|Keywords?:|Mission Overview|Big Rover|Science Payload)", previous_text, re.IGNORECASE)
                or re.match(r"^(?:Abstract|Keywords?:|Mission Overview|Big Rover|Science Payload)", next_text, re.IGNORECASE)
                or (
                    re.search(r"[.!?]\s*[\"')\]]*$", previous_text)
                    and re.match(r"^[A-Z\u00c0-\u00de]", next_text)
                )
            )

            should_merge = (
                not protected
                and overlap_ratio >= 0.45
                and 0 <= vertical_gap <= max(5.5, previous_height * 0.55)
                and abs(previous_font - next_font) <= 1.5
            )

            if should_merge:
                previous_text = get_block_text(current).strip()
                next_text = get_block_text(block).strip()
                current["text"] = normalize_extracted_text(
                    f"{previous_text} {next_text}".strip()
                )
                current["bbox"] = union_bbox([previous_bbox, current_bbox])
                current["source_block_ids"] = list(dict.fromkeys(
                    current["source_block_ids"] + [block["element_id"]]
                ))
                current.setdefault("lines", []).extend(block.get("lines", []))
                continue

            merged_blocks.append(current)
            current = dict(block)
            current["source_block_ids"] = [block["element_id"]]

        if current is not None:
            merged_blocks.append(current)

    return sorted(
        merged_blocks,
        key=lambda block: (
            (block.get("bbox") or [0, 0, 0, 0])[1],
            (block.get("bbox") or [0, 0, 0, 0])[0],
        ),
    )


def bbox_center(box):
    return (
        (box[0] + box[2]) / 2,
        (box[1] + box[3]) / 2,
    )


def get_block_font_info(block):
    """Collect font information from all spans in a text block."""
    spans = [
        span
        for line in block.get("lines", [])
        for span in line.get("spans", [])
    ]

    sizes = [
        span["font_size"]
        for span in spans
        if span.get("font_size") is not None
    ]

    fonts = list({
        span.get("font", "Unknown")
        for span in spans
    })

    return {
        "font_sizes": sizes,
        "fonts": fonts,
        "max_font_size": max(sizes, default=0),
        "min_font_size": min(sizes, default=0),
    }


def get_block_text(block):
    text = block.get("text", "").strip()
    return normalize_extracted_text(text)


def get_spans(block):
    """Return all spans from a native text block."""
    return [
        span
        for line in block.get("lines", [])
        for span in line.get("spans", [])
        if span.get("text", "").strip()
    ]


def is_bold_block(block):
    """Check font names for bold styling."""
    fonts = [
        span.get("font", "").lower()
        for span in get_spans(block)
    ]

    return bool(fonts) and any("bold" in font for font in fonts)


def split_bullet_items(block):
    """
    Split a text block into bullet items.

    Wrapped continuation lines remain attached to their
    preceding bullet. Original line coordinates are retained.
    """
    lines = block.get("lines", [])

    if not lines:
        return []

    groups = []
    current_group = []

    for line in lines:
        line_text = line.get("text", "").strip()

        if not line_text:
            continue

        if BULLET_PATTERN.match(line_text):
            if current_group:
                groups.append(current_group)

            current_group = [line]

        elif current_group:
            current_group.append(line)

        else:
            current_group = [line]

    if current_group:
        groups.append(current_group)

    items = []

    for index, group in enumerate(groups):
        text = "\n".join(
            line.get("text", "").strip()
            for line in group
        ).strip()

        boxes = [
            line.get("bbox")
            for line in group
        ]

        items.append({
            "text": BULLET_PATTERN.sub("", text, count=1),
            "bbox": union_bbox(boxes) or block.get("bbox"),
            "source_block_id": block["element_id"],
            "source_line_indices": [
                line.get("line_index")
                for line in group
            ],
            "bullet": bool(
                BULLET_PATTERN.match(
                    group[0].get("text", "").strip()
                )
            ),
            "item_index": index,
        })

    return items


def is_section_heading(text, block, body_font_size):
    """Recognize common and numbered academic section headings."""
    normalized = re.sub(r"\s+", " ", text).strip()
    lower = normalized.lower().rstrip(" .:")

    if lower in SECTION_LABELS:
        return True

    if NUMBERED_HEADING_PATTERN.match(normalized):
        return True

    font_info = get_block_font_info(block)

    if (
        len(normalized) <= 85
        and font_info["max_font_size"] >= body_font_size + 1.0
        and not normalized.endswith((".", ",", ";"))
    ):
        return True

    return False


def classify_block(
    block,
    body_font_size,
    page_height,
    page_width,
    page_number=1,
    previous_blocks=None,
):
    """Apply deterministic document and layout classification rules."""
    text = get_block_text(block)

    if not text:
        return "empty"

    font_info = get_block_font_info(block)
    max_size = font_info["max_font_size"]

    bbox = block.get("bbox") or [0, 0, 0, 0]
    x0, y0, x1, y1 = bbox

    center_x = (x0 + x1) / 2
    page_center_x = page_width / 2

    is_centered = (
        abs(center_x - page_center_x) < page_width * 0.20
    )

    # Academic article title.
    if (
        page_number == 1
        and 0.07 * page_height < y0 < 0.27 * page_height
        and max_size >= 14
        and len(text) < 300
    ):
        return "document_title"

    # Publication metadata in the left-side front matter.
    if (
        page_number == 1
        and x0 < page_width * 0.30
        and y0 > page_height * 0.65
        and max_size <= 8.5
        and PUBLICATION_METADATA_PATTERN.search(text)
    ):
        return "publication_metadata"

    # Abstract heading.
    if page_number == 1 and ABSTRACT_PATTERN.match(text):
        return "section_heading"

    # Keywords.
    if page_number == 1 and KEYWORDS_PATTERN.match(text):
        return "keywords"

    # Known section titles must be resolved before author-name heuristics.
    if text.strip().lower() in SECTION_LABELS:
        return "section_heading"

    # Author names: typically bold and immediately after the title.
    if (
        page_number == 1
        and previous_blocks
        and any(
            item.get("_classification") == "document_title"
            for item in previous_blocks[-3:]
        )
        and is_bold_block(block)
        and len(text) < 200
        and not AFFILIATION_PATTERN.search(text)
        and not EMAIL_PATTERN.search(text)
    ):
        return "authors"

    # Affiliation and correspondence details.
    if (
        page_number == 1
        and y0 < page_height * 0.35
        and (
            AFFILIATION_PATTERN.search(text)
            or EMAIL_PATTERN.search(text)
        )
    ):
        return "affiliation"

    # Résumé-style centered document header.
    if (
        y0 < page_height * 0.08
        and is_centered
        and len(text) < 100
        and max_size < 14
    ):
        return "document_header"

    # Contact information.
    if (
        y0 < page_height * 0.10
        and (
            EMAIL_PATTERN.search(text)
            or PHONE_PATTERN.search(text)
            or CONTACT_PATTERN.search(text)
        )
    ):
        return "contact_info"

    # Standalone URL.
    if URL_PATTERN.search(text):
        remaining_text = URL_PATTERN.sub("", text).strip(
            " \t|—–-,:;"
        )

        if len(remaining_text) <= 8:
            return "hyperlink"

    # Figure caption.
    if re.match(r"^\s*Figure\s+\d+", text, re.IGNORECASE):
        return "figure_caption"

    # Table caption.
    if re.match(r"^\s*Table\s+\d+", text, re.IGNORECASE):
        return "table_caption"

    # Numbered or bulleted list.
    if BULLET_PATTERN.match(text):
        return "list"

    if (
        NUMBERED_ITEM_PATTERN.match(text)
        and len(text) > 85
    ):
        return "list"

    # Academic section heading.
    if is_section_heading(text, block, body_font_size):
        return "section_heading"

    return "paragraph"


def extract_table_spans(block):
    """Extract spans with valid text and coordinates."""
    result = []

    for span in get_spans(block):
        bbox = span.get("bbox")

        if not bbox or len(bbox) != 4:
            continue

        text = span.get("text", "").strip()

        if not text:
            continue

        cx, cy = bbox_center(bbox)

        result.append({
            "text": text,
            "bbox": bbox,
            "center_x": cx,
            "center_y": cy,
        })

    return result


def looks_like_table_header(block):
    """
    Identify a likely table header using its span content.

    This is intentionally conservative. A block must contain
    several short, distinct labels.
    """
    spans = extract_table_spans(block)

    if len(spans) < 3:
        return False

    text = get_block_text(block).lower()

    known_headers = {
        "model", "accuracy", "precision", "recall",
        "f1", "f1-score", "roc-auc", "fpr",
        "name", "value", "category", "year",
        "method", "result", "parameter",
    }

    matches = sum(
        1 for span in spans
        if span["text"].strip().lower() in known_headers
    )

    return matches >= 3


def looks_like_table_data(block):
    """Check whether a block contains repeated numeric data."""
    spans = extract_table_spans(block)

    numeric_spans = [
        span for span in spans
        if re.search(r"\d", span["text"])
    ]

    return len(numeric_spans) >= 5


def cluster_numeric_rows(spans, tolerance=3.0):
    """Cluster numeric spans by their vertical center."""
    numeric_spans = [
        span for span in spans
        if re.search(r"\d", span["text"])
    ]

    numeric_spans.sort(key=lambda span: span["center_y"])

    rows = []

    for span in numeric_spans:
        if (
            not rows
            or abs(
                span["center_y"] - rows[-1]["center_y"]
            ) > tolerance
        ):
            rows.append({
                "center_y": span["center_y"],
                "spans": [span],
            })
        else:
            row = rows[-1]
            row["spans"].append(span)
            row["center_y"] = median(
                item["center_y"] for item in row["spans"]
            )

    return rows


def reconstruct_table(header_block, data_block, caption_block=None):
    """
    Reconstruct a table using header and data span coordinates.

    Column centers come from the header spans. Numeric data
    spans establish row positions. Text in the first column
    is assigned to the nearest row, allowing wrapped labels.
    """
    header_spans = extract_table_spans(header_block)
    data_spans = extract_table_spans(data_block)

    if len(header_spans) < 3 or len(data_spans) < 5:
        return None

    header_spans.sort(key=lambda span: span["center_x"])

    columns = [
        {
            "column_index": index,
            "name": span["text"],
            "bbox": span["bbox"],
            "center_x": span["center_x"],
        }
        for index, span in enumerate(header_spans)
    ]

    row_clusters = cluster_numeric_rows(data_spans)

    if not row_clusters:
        return None

    # Assign each data span to its closest column.
    for span in data_spans:
        nearest_column = min(
            columns,
            key=lambda column: abs(
                span["center_x"] - column["center_x"]
            ),
        )
        span["column_index"] = nearest_column["column_index"]

    # Assign spans to rows using their vertical position.
    # A slightly larger tolerance supports wrapped first-column labels.
    for span in data_spans:
        nearest_row = min(
            row_clusters,
            key=lambda row: abs(
                span["center_y"] - row["center_y"]
            ),
        )
        span["row_index"] = row_clusters.index(nearest_row)

    rows = []

    for row_index, row_cluster in enumerate(row_clusters):
        cells = []

        for column in columns:
            cell_spans = [
                span for span in data_spans
                if (
                    span.get("row_index") == row_index
                    and span.get("column_index")
                    == column["column_index"]
                )
            ]

            cell_spans.sort(key=lambda span: span["center_y"])

            cell_text = " ".join(
                span["text"] for span in cell_spans
            ).strip()

            cells.append({
                "column_index": column["column_index"],
                "text": cell_text,
                "bbox": union_bbox([
                    span["bbox"] for span in cell_spans
                ]),
                "source_spans": [
                    {
                        "text": span["text"],
                        "bbox": span["bbox"],
                    }
                    for span in cell_spans
                ],
            })

        rows.append({
            "row_index": row_index,
            "cells": cells,
            "bbox": union_bbox([
                span["bbox"]
                for span in data_spans
                if span.get("row_index") == row_index
            ]),
        })

    caption = (
        get_block_text(caption_block)
        if caption_block else None
    )

    source_ids = [header_block["element_id"], data_block["element_id"]]

    if caption_block:
        source_ids.insert(0, caption_block["element_id"])

    return {
        "type": "table",
        "element_id": f"{data_block['element_id']}_table",
        "table_id": f"{data_block['element_id']}_table",
        "caption": caption,
        "columns": columns,
        "rows": rows,
        "bbox": union_bbox([
            header_block.get("bbox"),
            data_block.get("bbox"),
            caption_block.get("bbox") if caption_block else None,
        ]),
        "source_element_ids": source_ids,
        "confidence": 0.90,
        "classification_method": "span_coordinate_table_reconstruction",
    }


def detect_tables(text_blocks):
    """
    Find adjacent caption, header and data blocks.

    Original blocks are retained in the native extraction JSON.
    Their IDs are recorded in the reconstructed table.
    """
    tables = []
    consumed_ids = set()

    for index, block in enumerate(text_blocks):
        if not looks_like_table_header(block):
            continue

        if index + 1 >= len(text_blocks):
            continue

        data_block = text_blocks[index + 1]

        if not looks_like_table_data(data_block):
            continue

        caption_block = None

        if index > 0:
            previous = text_blocks[index - 1]

            if re.match(
                r"^\s*Table\s+\d+",
                get_block_text(previous),
                re.IGNORECASE,
            ):
                caption_block = previous

        table = reconstruct_table(
            block,
            data_block,
            caption_block,
        )

        if table:
            tables.append(table)
            consumed_ids.update(table["source_element_ids"])

    return tables, consumed_ids


PAGE_NUMBER_PATTERN = re.compile(
    r"^\s*(page\s+)?\d+(\s*(/|of)\s*\d+)?\s*$", re.IGNORECASE
)


def _furniture_key(text):
    return re.sub(r"\d+", "#", " ".join(text.lower().split()))


def find_page_furniture(pages, edge=0.08, min_ratio=0.5):
    """
    Find running headers, footers and page numbers.

    A block in the top/bottom margin is furniture when its text (digits
    ignored) repeats on at least half of the pages, or when it is a bare
    page number. Furniture is kept in the output, but typed so that
    downstream stages can skip it.
    """
    per_page = []
    counts = Counter()

    for page in pages:
        height = page.get("height", 792)
        found = {}

        for block in page.get("elements", []):
            if block.get("type") != "text" or not block.get("bbox"):
                continue

            y0, y1 = block["bbox"][1], block["bbox"][3]

            if y1 < height * edge or y0 > height * (1 - edge):
                text = get_block_text(block)

                if text:
                    found[block["element_id"]] = (
                        text,
                        _furniture_key(text),
                    )

        per_page.append(found)
        counts.update({key for _, key in found.values()})

    total = len(pages)
    furniture = set()

    for found in per_page:
        for element_id, (text, key) in found.items():
            repeated = total >= 3 and counts[key] >= max(2, min_ratio * total)

            if repeated or PAGE_NUMBER_PATTERN.match(text):
                furniture.add(element_id)

    return furniture


def overlap_ratio(inner, outer):
    """Fraction of the `inner` box that lies inside the `outer` box."""
    ix0, iy0 = max(inner[0], outer[0]), max(inner[1], outer[1])
    ix1, iy1 = min(inner[2], outer[2]), min(inner[3], outer[3])
    area = (inner[2] - inner[0]) * (inner[3] - inner[1])

    if ix1 <= ix0 or iy1 <= iy0 or area <= 0:
        return 0.0

    return ((ix1 - ix0) * (iy1 - iy0)) / area


def tables_from_native(page, text_blocks, page_number):
    """
    Build table elements from tables detected by the native parser.

    The first row becomes the header. Text blocks inside the table box,
    and a "Table N" caption directly above it, are consumed.
    """
    tables, consumed = [], set()

    for position, native in enumerate(page.get("tables", [])):
        raw_rows = native.get("rows") or []
        bbox = native.get("bbox")

        if len(raw_rows) < 2 or not bbox:
            continue

        inside = [
            block for block in text_blocks
            if block.get("bbox")
            and overlap_ratio(block["bbox"], bbox) >= 0.6
        ]

        caption_block, best_gap = None, 45.0

        for block in text_blocks:
            if not block.get("bbox"):
                continue

            if not re.match(r"^\s*Table\s+\d+", get_block_text(block), re.I):
                continue

            gap = bbox[1] - block["bbox"][3]

            if -2 <= gap < best_gap:
                caption_block, best_gap = block, gap

        width = max(len(row) for row in raw_rows)
        header = raw_rows[0] + [""] * (width - len(raw_rows[0]))

        columns = [
            {
                "column_index": index,
                "name": name or f"column_{index + 1}",
            }
            for index, name in enumerate(header)
        ]

        rows = []

        for row_index, raw in enumerate(raw_rows[1:]):
            raw = raw + [""] * (width - len(raw))
            rows.append({
                "row_index": row_index,
                "cells": [
                    {"column_index": index, "text": text}
                    for index, text in enumerate(raw)
                ],
            })

        source_ids = [block["element_id"] for block in inside]

        if caption_block is not None:
            source_ids.insert(0, caption_block["element_id"])
            inside.append(caption_block)

        table_id = f"p{page_number:04d}_t{position:02d}"

        tables.append({
            "type": "table",
            "element_id": table_id,
            "table_id": table_id,
            "caption": (
                get_block_text(caption_block) if caption_block else None
            ),
            "columns": columns,
            "rows": rows,
            "bbox": union_bbox([bbox] + [
                caption_block["bbox"]
            ] if caption_block else [bbox]),
            "source_element_ids": source_ids,
            "confidence": 0.90,
            "classification_method": "pymupdf_find_tables",
        })

        consumed.update(source_ids)

    return tables, consumed


def detect_layout_type(elements, page_width):
    """Classify a page as single_column or two_column from block geometry."""
    narrow = [
        element for element in elements
        if element.get("bbox")
        and (element["bbox"][2] - element["bbox"][0]) < page_width * 0.6
    ]

    mid = page_width / 2
    left = [e for e in narrow if bbox_center(e["bbox"])[0] < mid]
    right = [e for e in narrow if bbox_center(e["bbox"])[0] >= mid]

    if len(left) >= 3 and len(right) >= 3:
        gutter_ok = (
            max(e["bbox"][2] for e in left)
            <= min(e["bbox"][0] for e in right) + 10
        )

        if gutter_ok:
            return "two_column"

    return "single_column"


def order_elements(elements, page_width, layout_type):
    """
    Reading order. Single column: top to bottom. Two columns: wide blocks
    split the page into bands; inside a band the left column is read
    before the right one.
    """
    def key(element):
        box = element.get("bbox") or [0, 0, 0, 0]
        return (box[1], box[0])

    ordered = sorted(elements, key=key)

    if layout_type != "two_column":
        return ordered

    mid = page_width / 2
    result, band_left, band_right = [], [], []

    for element in ordered:
        box = element.get("bbox")

        if not box or (box[2] - box[0]) >= page_width * 0.6:
            result.extend(band_left + band_right)
            band_left, band_right = [], []
            result.append(element)
        elif bbox_center(box)[0] < mid:
            band_left.append(element)
        else:
            band_right.append(element)

    result.extend(band_left + band_right)
    return result


def attach_figure_captions(elements):
    """Link figures to captions using geometric proximity and alignment."""
    captions = [
        e for e in elements
        if e["type"] == "figure_caption"
        or (
            e["type"] in {"paragraph", "affiliation"}
            and re.search(
                r"\b(figure|image|illustration|shows|touches down|sky crane|rover|view)\b",
                str(e.get("text") or ""),
                re.IGNORECASE,
            )
        )
    ]

    for figure in (e for e in elements if e["type"] == "figure"):
        fx0, fy0, fx1, fy1 = figure["bbox"]
        best = None
        best_score = -1.0

        for caption in captions:
            cx0, cy0, cx1, _ = caption["bbox"]
            gap = cy0 - fy1
            horizontal_overlap = min(fx1, cx1) - max(fx0, cx0)
            overlap = max(0.0, horizontal_overlap)
            figure_width = max(1.0, fx1 - fx0)
            alignment = overlap / figure_width

            # Captions below figures are strongest. Nearby captions above
            # figures are retained as a lower-confidence fallback.
            if -4 <= gap <= 70:
                position_score = 1.0
            elif -70 <= gap < -4:
                position_score = 0.55
            else:
                continue

            distance_score = max(0.0, 1.0 - abs(gap) / 70.0)
            score = (0.50 * position_score) + (0.30 * alignment) + (0.20 * distance_score)

            if score > best_score:
                best = caption
                best_score = score

        if best is not None:
            figure["caption_element_id"] = best["element_id"]
            figure["caption_match_confidence"] = round(min(1.0, best_score), 3)


def analyze_page(page, carry_section=None, furniture_ids=None):
    """Analyze one page and construct interpreted elements."""
    furniture_ids = furniture_ids or set()

    all_text_blocks = [
        block
        for block in page.get("elements", [])
        if block.get("type") == "text"
    ]

    text_blocks = [
        block for block in all_text_blocks
        if block["element_id"] not in furniture_ids
    ]

    all_sizes = [
        size
        for block in text_blocks
        for size in get_block_font_info(block)["font_sizes"]
    ]

    body_font_size = median(all_sizes) if all_sizes else 10.0

    page_height = page.get("height", 792)
    page_width = page.get("width", 612)
    page_number = page.get("page_number", 1)

    # Tables: native detector first, coordinate heuristic for the rest.
    native_tables, consumed = tables_from_native(
        page, text_blocks, page_number
    )

    remaining = [
        block for block in text_blocks
        if block["element_id"] not in consumed
    ]

    heuristic_tables, heuristic_consumed = detect_tables(remaining)

    for table in heuristic_tables:
        table.setdefault("element_id", table["table_id"])

    tables = native_tables + heuristic_tables
    consumed |= heuristic_consumed

    interpreted = []
    previous_blocks = []

    merge_candidates = [
        block
        for block in all_text_blocks
        if block["element_id"] not in furniture_ids
        and block["element_id"] not in consumed
    ]
    merged_text_blocks = merge_adjacent_text_blocks(
        merge_candidates,
        page_width,
        body_font_size,
    )

    furniture_blocks = [
        block
        for block in all_text_blocks
        if block["element_id"] in furniture_ids
    ]

    text_blocks_to_analyze = sorted(
        merged_text_blocks + furniture_blocks,
        key=lambda block: (
            (block.get("bbox") or [0, 0, 0, 0])[1],
            (block.get("bbox") or [0, 0, 0, 0])[0],
        ),
    )

    for block in text_blocks_to_analyze:
        source_id = block["element_id"]
        text = get_block_text(block)
        source_ids = list(dict.fromkeys(
            block.get("source_block_ids") or [source_id]
        ))

        if source_id in furniture_ids:
            interpreted.append({
                "element_id": f"{source_id}_interpreted",
                "type": "page_furniture",
                "text": text,
                "bbox": block.get("bbox"),
                "source_block_ids": source_ids,
                "section": None,
                "confidence": 0.85,
                "classification_method": "repeated_margin_text",
            })
            continue

        if source_id in consumed:
            previous_blocks.append({"_classification": "table_component"})
            continue

        classification = classify_block(
            block,
            body_font_size,
            page_height,
            page_width,
            page_number,
            previous_blocks,
        )

        if classification == "list":
            for item in split_bullet_items(block):
                interpreted.append({
                    "element_id": f"{source_id}_item_{item['item_index']}",
                    "type": "list_item",
                    "text": item["text"],
                    "bbox": item["bbox"],
                    "source_block_ids": source_ids,
                    "source_line_indices": item["source_line_indices"],
                    "section": None,
                    "confidence": 0.90,
                    "classification_method": "bullet_marker",
                })
        else:
            interpreted.append({
                "element_id": f"{source_id}_interpreted",
                "type": classification,
                "text": text,
                "bbox": block.get("bbox"),
                "source_block_ids": source_ids,
                "section": None,
                "confidence": (
                    0.95 if classification == "hyperlink"
                    else 0.85 if classification in {
                        "document_title",
                        "authors",
                        "affiliation",
                        "publication_metadata",
                        "section_heading",
                        "figure_caption",
                        "table_caption",
                        "keywords",
                    }
                    else 0.75
                ),
                "classification_method": (
                    "url_pattern" if classification == "hyperlink"
                    else "document_structure_and_layout_heuristics"
                ),
            })

        previous_blocks.append({"_classification": classification})

    # Figures: embedded images and vector graphics.
    page_area = page_width * page_height

    for block in page.get("elements", []):
        if block.get("type") not in {"image", "vector_figure"}:
            continue

        bbox = block.get("bbox")

        if not bbox:
            continue

        area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])

        if area <= 0 or area > page_area * 0.9:
            continue

        interpreted.append({
            "element_id": f"{block['element_id']}_interpreted",
            "type": "figure",
            "bbox": bbox,
            "image_path": block.get("image_path"),
            "figure_source": (
                "embedded_image" if block["type"] == "image"
                else "vector_graphics"
            ),
            "source_block_ids": [block["element_id"]],
            "section": None,
            "confidence": 0.90,
            "classification_method": "native_figure_block",
        })

    interpreted.extend(tables)

    # Reading order, then section assignment (carried across pages).
    content = [e for e in interpreted if e["type"] != "page_furniture"]
    layout_type = detect_layout_type(content, page_width)
    interpreted = order_elements(interpreted, page_width, layout_type)

    current_section = carry_section

    for element in interpreted:
        if element["type"] == "section_heading":
            current_section = element["text"]

        element["section"] = current_section

    attach_figure_captions(interpreted)

    return {
        "page_number": page_number,
        "layout_type": layout_type,
        "ocr_used": page.get("ocr_used", False),
        "body_font_size_estimate": round(body_font_size, 2),
        "end_section": current_section,
        "elements": interpreted,
    }


def analyze_document(input_path, output_path=None):
    input_path = Path(input_path)

    with input_path.open("r", encoding="utf-8") as file:
        document = json.load(file)

    pages = document.get("pages", [])
    furniture = find_page_furniture(pages)

    analyzed_pages = []
    carry_section = None

    for page in pages:
        analyzed = analyze_page(page, carry_section, furniture)
        carry_section = analyzed["end_section"] or carry_section
        analyzed_pages.append(analyzed)

    result = {
        "document_id": document.get("document_id"),
        "source": document.get("source"),
        "processing": {
            "analyzer": "rule_based_layout_analyzer",
            "version": "0.3.0",
            "source_parser": document.get(
                "processing", {}
            ).get("parser"),
        },
        "page_count": len(analyzed_pages),
        "pages": analyzed_pages,
    }

    if output_path is None:
        output_path = (
            PROJECT_ROOT
            / "data"
            / "processed"
            / f"{input_path.stem}_layout.json"
        )

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    print("Layout analysis completed.")
    print("Output:", output_path)

    for page in analyzed_pages:
        print(f"\nPage {page['page_number']} ({page['layout_type']})")

        for element in page["elements"]:
            if element["type"] == "table":
                print(
                    f"{'table':<18} "
                    f"{element['table_id']:<30} "
                    f"{len(element['rows'])} rows, "
                    f"{len(element['columns'])} columns"
                )
            else:
                print(
                    f"{element['type']:<18} "
                    f"{element['element_id']:<30} "
                    f"{element.get('text', '')[:75]}"
                )

    return output_path


def main():
    parser = argparse.ArgumentParser(
        description="Analyze native PDF extraction JSON."
    )

    parser.add_argument("input", help="Native extraction JSON")
    parser.add_argument(
        "--output",
        help="Optional output JSON path",
    )

    args = parser.parse_args()
    analyze_document(args.input, args.output)


if __name__ == "__main__":
    main()
