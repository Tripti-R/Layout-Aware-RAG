
import json
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]

JSON_FILE = BASE_DIR / "data/processed/llm_inspection_compact.json"
PROMPT_FILE = BASE_DIR / "data/processed/llm_inspection_prompt.txt"
OUTPUT_FILE = BASE_DIR / "data/processed/llm_inspection_result.json"

MODEL = "qwen2.5:7b-instruct"

def main():
    document = json.loads(JSON_FILE.read_text(encoding="utf-8"))
    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    document_text = json.dumps(document, ensure_ascii=False)

    print("Document pages:", len(document["pages"]))
    print("Document elements:", sum(
        len(page["elements"]) for page in document["pages"]
    ))
    print("Document characters:", len(document_text))
    print("First element ID:", document["pages"][0]["elements"][0]["element_id"])
    print("Last page:", document["pages"][-1]["page_number"])
    request_data = {
        "model": MODEL,
        "stream": False,
        "format": "json",
        "options": {
            "temperature": 0
        },
        "messages": [
            {
                "role": "system",
                "content": prompt
            },
            {
                "role": "user",
                "content": document_text            }
        ]
    }

    request = urllib.request.Request(
        "http://localhost:11434/api/chat",
        data=json.dumps(request_data).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )

    print("Sending PDF extraction data to Ollama...")

    with urllib.request.urlopen(request, timeout=600) as response:
        result = json.loads(response.read().decode("utf-8"))

    model_output = result["message"]["content"]
    print("Model:", result.get("model"))
    print("Prompt tokens:", result.get("prompt_eval_count"))
    print("Generated tokens:", result.get("eval_count"))
    print("Done reason:", result.get("done_reason"))
    print("Response preview:", model_output[:2000])

    parsed_output = json.loads(model_output)

    OUTPUT_FILE.write_text(
        json.dumps(parsed_output, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print(f"Analysis saved: {OUTPUT_FILE}")
    print(f"Detected structures: {len(parsed_output.get('detected_structures', []))}")
    print(f"Uncertain elements: {len(parsed_output.get('uncertain_elements', []))}")


if __name__ == "__main__":
    main()
