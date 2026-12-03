# PDF Extractor GUI (React)

This is a small React + Vite UI that uploads a PDF and runs one of 5 extractors.

## 1) Start the backend (FastAPI)

From the repo root:

```bash
python -m pip install -r requirement.txt
python -m uvicorn app.api.server:app --reload --port 8000
```

## 2) Start the frontend (Vite)

```bash
cd web-ui
npm install
npm run dev
```

Then open: http://localhost:5173

## Notes

- Outputs are written under `data/processed/<tool>/`.
- PyMuPDF outputs are written under `data/processed/pymopdf/`.

## Recommended Python

Some of these PDF tools (Marker/PaddleOCR/Unstructured) may not support Python 3.14 yet.
Use the included Python 3.11 env:

`ash
.\\.venv311\\Scripts\\python.exe -m pip install -r requirement.txt
.\\.venv311\\Scripts\\python.exe -m uvicorn app.api.server:app --reload --port 8000
`\n
