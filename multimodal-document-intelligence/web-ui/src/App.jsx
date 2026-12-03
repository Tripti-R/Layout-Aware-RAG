import React, { useMemo, useState } from "react";
import { fetchResult, processPdf } from "./api.js";

const TOOLS = [
  { id: "docling", label: "Docling" },
  { id: "marker", label: "Marker" },
  { id: "pymupdf", label: "PyMuPDF" },
  { id: "paddleocr", label: "PaddleOCR" },
  { id: "unstructured", label: "Unstructured" }
];

function pretty(obj) {
  try {
    return JSON.stringify(obj, null, 2);
  } catch {
    return String(obj);
  }
}

export default function App() {
  const [file, setFile] = useState(null);
  const [busyTool, setBusyTool] = useState(null);
  const [errors, setErrors] = useState({});
  const [runs, setRuns] = useState({});
  const [viewer, setViewer] = useState({ open: false, title: "", content: "" });

  const canRun = useMemo(() => !!file && !busyTool, [file, busyTool]);

  async function runTool(toolId) {
    if (!file) return;

    setBusyTool(toolId);
    setErrors((p) => ({ ...p, [toolId]: null }));

    try {
      const result = await processPdf(toolId, file);
      setRuns((p) => ({ ...p, [toolId]: result }));
    } catch (err) {
      setErrors((p) => ({ ...p, [toolId]: err.message || String(err) }));
    } finally {
      setBusyTool(null);
    }
  }

  async function openFile(output) {
    try {
      const res = await fetchResult(output.relative_path);
      setViewer({
        open: true,
        title: output.relative_path,
        content: pretty(res.data)
      });
    } catch (err) {
      setViewer({
        open: true,
        title: output.relative_path,
        content: `Failed to load: ${err.message || String(err)}`
      });
    }
  }

  return (
    <div className="page">
      <header className="header">
        <h1>PDF Extractor GUI</h1>
        <p className="sub">Upload a PDF → run one tool → view output paths + JSON.</p>
      </header>

      <section className="card">
        <label className="fileRow">
          <span className="fileLabel">PDF</span>
          <input
            type="file"
            accept="application/pdf"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
          />
        </label>
        {file ? <div className="hint">Selected: {file.name}</div> : null}

        <div className="toolbar">
          {TOOLS.map((t) => (
            <button
              key={t.id}
              className="btn"
              disabled={!canRun}
              onClick={() => runTool(t.id)}
              title={t.id}
            >
              {busyTool === t.id ? `Running ${t.label}...` : t.label}
            </button>
          ))}
        </div>
      </section>

      <section className="grid">
        {TOOLS.map((t) => {
          const run = runs[t.id];
          const err = errors[t.id];

          return (
            <div className="card" key={t.id}>
              <div className="cardTitle">
                <h2>{t.label}</h2>
                <code className="muted">{t.id}</code>
              </div>

              {err ? <div className="error">{err}</div> : null}

              {!run ? (
                <div className="hint">No run yet.</div>
              ) : (
                <>
                  <div className="kv">
                    <div className="k">document_id</div>
                    <div className="v"><code>{run.document_id}</code></div>
                  </div>

                  <div className="kv">
                    <div className="k">uploaded_pdf</div>
                    <div className="v"><code>{run.uploaded_pdf}</code></div>
                  </div>

                  <div className="outputs">
                    {run.outputs?.map((o) => (
                      <div className="outputRow" key={o.relative_path}>
                        <div className="outMeta">
                          <div className="outName"><strong>{o.name}</strong></div>
                          <div className="outPath"><code>{o.relative_path}</code></div>
                        </div>
                        <div className="outActions">
                          <button className="btnSmall" onClick={() => navigator.clipboard.writeText(o.relative_path)}>
                            Copy
                          </button>
                          <button className="btnSmall" onClick={() => openFile(o)}>
                            View
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>
          );
        })}
      </section>

      {viewer.open ? (
        <div className="modal" role="dialog" aria-modal="true">
          <div className="modalBody">
            <div className="modalHeader">
              <div className="modalTitle"><code>{viewer.title}</code></div>
              <button className="btnSmall" onClick={() => setViewer({ open: false, title: "", content: "" })}>
                Close
              </button>
            </div>
            <pre className="viewer">{viewer.content}</pre>
          </div>
        </div>
      ) : null}
    </div>
  );
}
