"""Measure retrieval quality on a small, hand-written question set.

    python scripts/eval_retrieval.py --document-id <id> --questions eval/questions.json --k 3

questions.json:
    [{"question": "What is the recall of XGBoost?", "page": 7, "type": "table"}, ...]
      page  = page that holds the answer
      type  = text | table | figure   (used only to group the report)

A question is a hit@k when any of the top-k chunks covers the expected page.

To show what the vision model adds, ingest the same PDF twice under different file names
(once with ENABLE_VLM=false), evaluate both document ids and compare the "figure" rows.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage.vector_index import search  # noqa: E402


def evaluate(document_id: str, questions: list[dict], k: int = 3) -> dict:
    groups: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    misses = []

    for item in questions:
        results = search(document_id, item["question"], k=k)
        page = item["page"]
        covers = [r["page_start"] <= page <= r["page_end"] for r in results]
        hit_1, hit_k = bool(covers and covers[0]), any(covers)
        groups[item.get("type", "all")].append((hit_1, hit_k))
        groups["ALL"].append((hit_1, hit_k))
        if not hit_k:
            misses.append({"question": item["question"], "expected_page": page,
                           "got_pages": [r["page_start"] for r in results]})

    summary = {
        name: {"n": len(rows), "hit@1": sum(a for a, _ in rows) / len(rows),
               f"hit@{k}": sum(b for _, b in rows) / len(rows)}
        for name, rows in groups.items()
    }
    return {"k": k, "summary": summary, "misses": misses}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--document-id", required=True)
    parser.add_argument("--questions", required=True, type=Path)
    parser.add_argument("--k", type=int, default=3)
    args = parser.parse_args()

    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    report = evaluate(args.document_id, questions, args.k)

    k = report["k"]
    hit_key = "hit@" + str(k)
    print("\nRetrieval results for " + args.document_id + " (k=" + str(k) + ")")
    print(f"{'type':<10}{'n':>4}{'hit@1':>9}{'hit@k':>9}")
    for name, row in sorted(report["summary"].items(), key=lambda kv: kv[0] == "ALL"):
        print(f"{name:<10}{row['n']:>4}{row['hit@1']:>9.2f}{row[hit_key]:>9.2f}")
    if report["misses"]:
        print("\nMisses:")
        for miss in report["misses"]:
            print(" -", miss)


if __name__ == "__main__":
    main()
