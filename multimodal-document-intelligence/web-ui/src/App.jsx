import React, { useEffect, useMemo, useState } from "react";
import { buildTextIndex, fetchResult, listDocuments, processImages, processPdf, reconstructDocument, searchDocument } from "./api.js";

const TOOLS = [
  { id: "docling", label: "Docling" },
  { id: "marker", label: "Marker" },
  { id: "pymupdf", label: "PyMuPDF (full pipeline)" },
  { id: "pymupdf4llm", label: "PyMuPDF4LLM" },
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
  const [imageBusy, setImageBusy] = useState(false);
  const [imageRun, setImageRun] = useState(null);
  const [imageError, setImageError] = useState(null);
  const [reconstructionBusy, setReconstructionBusy] = useState(false);
  const [reconstructionRun, setReconstructionRun] = useState(null);
  const [reconstructionError, setReconstructionError] = useState(null);
  const [reconstructionStep, setReconstructionStep] = useState(-1);

  const canRun = useMemo(() => !!file && !busyTool, [file, busyTool]);

  const [docs, setDocs] = useState([]);
  const [searchDoc, setSearchDoc] = useState("");
  const [query, setQuery] = useState("");
  const [chunkType, setChunkType] = useState("");
  const [hits, setHits] = useState([]);
  const [searchError, setSearchError] = useState(null);
  const [searching, setSearching] = useState(false);
  const [textIndexBusy, setTextIndexBusy] = useState(false);
  const [textIndexRun, setTextIndexRun] = useState(null);
  const [textIndexError, setTextIndexError] = useState(null);

  async function refreshDocs() {
    try {
      const list = await listDocuments();
      setDocs(list);
      if (list.length && !list.some((d) => d.document_id === searchDoc)) {
        setSearchDoc(list[list.length - 1].document_id);
      }
    } catch {
      /* backend may not be running yet */
    }
  }

  useEffect(() => {
    refreshDocs();
  }, []);

  async function runSearch(e) {
    e.preventDefault();
    if (!searchDoc || !query.trim()) return;
    setSearching(true);
    setSearchError(null);
    try {
      setHits(await searchDocument(searchDoc, query, 5, chunkType));
    } catch (err) {
      setHits([]);
      setSearchError(err.message || String(err));
    } finally {
      setSearching(false);
    }
  }

  async function runTool(toolId) {
    if (!file) return;

    setBusyTool(toolId);
    setErrors((p) => ({ ...p, [toolId]: null }));

    try {
      const result = await processPdf(toolId, file);
      setRuns((p) => ({ ...p, [toolId]: result }));
      refreshDocs();
    } catch (err) {
      setErrors((p) => ({ ...p, [toolId]: err.message || String(err) }));
    } finally {
      setBusyTool(null);
    }
  }

  async function runImageUnderstanding() {
    const layout = runs.pymupdf?.outputs?.find((output) => output.name === "layout");
    if (!layout) {
      setImageError("Run PyMuPDF first to create the layout JSON.");
      return;
    }

    setImageBusy(true);
    setImageError(null);
    try {
      setImageRun(await processImages(layout.relative_path, true));
    } catch (err) {
      setImageRun(null);
      setImageError(err.message || String(err));
    } finally {
      setImageBusy(false);
    }
  }

  async function runReconstruction() {
    const documentId = runs.pymupdf?.document_id;
    if (!documentId || !imageRun) return;

    setReconstructionBusy(true);
    setReconstructionError(null);
    setReconstructionRun(null);

    const stages = [0, 1, 2, 3, 4, 5];
    for (let index = 0; index < stages.length; index += 1) {
      setReconstructionStep(index);
      await new Promise((resolve) => setTimeout(resolve, 220));
    }

    try {
      const result = await reconstructDocument(documentId);
      setReconstructionRun(result);
      setReconstructionStep(5);
    } catch (err) {
      setReconstructionRun(null);
      setReconstructionError(err.message || String(err));
    } finally {
      setReconstructionBusy(false);
    }
  }

  async function runTextIndexing() {
    const documentId = runs.pymupdf?.document_id;
    if (!documentId) {
      setTextIndexError("Run PyMuPDF first to create unified text blocks.");
      return;
    }

    setTextIndexBusy(true);
    setTextIndexError(null);
    try {
      setTextIndexRun(await buildTextIndex(documentId));
      await refreshDocs();
    } catch (err) {
      setTextIndexRun(null);
      setTextIndexError(err.message || String(err));
    } finally {
      setTextIndexBusy(false);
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
          <button
            className="btn"
            disabled={!runs.pymupdf || imageBusy}
            onClick={runImageUnderstanding}
          >
            {imageBusy ? "Processing images..." : "Search Image Processing"}
          </button>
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

      <section className="card">
        <div className="cardTitle">
          <h2>Text Chunks &amp; Embeddings</h2>
          <code className="muted">text only · nomic-embed-text</code>
        </div>

        <div className="toolbar">
          <button
            className="btn"
            disabled={!runs.pymupdf || textIndexBusy}
            onClick={runTextIndexing}
          >
            {textIndexBusy ? "Building text index..." : "Get Text Chunks & Embeddings"}
          </button>
        </div>

        {!runs.pymupdf ? (
          <div className="hint">Run PyMuPDF first to create unified text blocks.</div>
        ) : null}
        {textIndexError ? <div className="error">{textIndexError}</div> : null}

        {textIndexRun ? (
          <>
            <div className="hitMeta">
              {textIndexRun.meta.chunk_count} text chunks · {textIndexRun.meta.dimension}-dim embeddings · text blocks only
            </div>

            <div className="chunkGrid">
              {textIndexRun.chunks.map((chunk) => (
                <div className="chunkCard" key={chunk.chunk_id}>
                  <div className="hitMeta">
                    <strong>Text chunk</strong> · page {chunk.page_start}
                    {chunk.page_end !== chunk.page_start ? `-${chunk.page_end}` : ""}
                    {chunk.section ? ` · ${chunk.section}` : ""}
                  </div>
                  <pre className="hitText">{chunk.text}</pre>
                  {chunk.sentences?.length ? (
                    <details className="sentenceDetails">
                      <summary>{chunk.sentences.length} sentences</summary>
                      <ol>
                        {chunk.sentences.map((sentence, index) => (
                          <li key={`${chunk.chunk_id}-sentence-${index}`}>{sentence}</li>
                        ))}
                      </ol>
                    </details>
                  ) : null}
                  <div className="outActions">
                    <button
                      type="button"
                      className="btnSmall"
                      onClick={() => navigator.clipboard.writeText(chunk.text)}
                    >
                      Copy text
                    </button>
                  </div>
                </div>
              ))}
            </div>

            <div className="outputs">
              {Object.entries(textIndexRun.paths).map(([name, path]) => (
                <div className="outputRow" key={name}>
                  <div className="outMeta">
                    <div className="outName"><strong>text_{name}</strong></div>
                    <div className="outPath"><code>{path}</code></div>
                  </div>
                  <div className="outActions">
                    <button
                      type="button"
                      className="btnSmall"
                      onClick={() => navigator.clipboard.writeText(path)}
                    >
                      Copy
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </>
        ) : null}
      </section>

      <section className="card">
        <div className="cardTitle">
          <h2>Unified Document Reconstruction</h2>
          <code className="muted">layout → normalized canonical JSON</code>
        </div>

        {(() => {
          const reconstructionSteps = [
            { label: "Discover", detail: "Layout, native, vision, Docling, Unstructured" },
            { label: "Normalize", detail: "Common element types and provenance" },
            { label: "Match", detail: "IDs, geometry and text similarity" },
            { label: "Reading order", detail: "Page, column and heading structure" },
            { label: "Assemble", detail: "Sections, tables, figures and assets" },
            { label: "Validate", detail: "IDs, pages, assets and relationships" }
          ];
          const layoutReady = Boolean(runs.pymupdf?.outputs?.find((output) => output.name === "layout"));
          const canReconstruct = layoutReady && Boolean(imageRun) && !reconstructionBusy;

          return (
            <>
              <div className="pipeline">
                {reconstructionSteps.map((step, index) => {
                  const complete = reconstructionStep > index || Boolean(reconstructionRun);
                  const active = reconstructionBusy && reconstructionStep === index;
                  return (
                    <div className={`pipeStep ${complete ? "complete" : ""} ${active ? "active" : ""}`} key={step.label}>
                      <div className="pipeMarker">{complete ? "✓" : index + 1}</div>
                      <div>
                        <strong>{step.label}</strong>
                        <div className="pipeDetail">{step.detail}</div>
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="toolbar">
                <button className="btn" disabled={!canReconstruct} onClick={runReconstruction}>
                  {reconstructionBusy ? "Reconstructing..." : "Reconstruct"}
                </button>
              </div>

              {!layoutReady ? (
                <div className="hint">Checkpoint 1: Run PyMuPDF first.</div>
              ) : !imageRun ? (
                <div className="hint">Checkpoint 2: Complete Image Processing first.</div>
              ) : null}
              {reconstructionError ? <div className="error">{reconstructionError}</div> : null}

              {reconstructionRun ? (
                <>
                  <div className="kv">
                    <div className="k">document_id</div>
                    <div className="v"><code>{reconstructionRun.document_id}</code></div>
                  </div>
                  <div className="hitMeta">
                    {reconstructionRun.processing.statistics.page_count} pages · {reconstructionRun.processing.statistics.element_count} elements · {reconstructionRun.processing.statistics.figure_elements} figures · {reconstructionRun.processing.statistics.table_elements} tables · {reconstructionRun.processing.statistics.section_count} sections
                  </div>
                  <div className="outputs">
                    <div className="outputRow">
                      <div className="outMeta">
                        <div className="outName"><strong>canonical_document</strong></div>
                        <div className="outPath"><code>{reconstructionRun.processing.output_path}</code></div>
                      </div>
                      <div className="outActions">
                        <button type="button" className="btnSmall" aria-label="Copy canonical document path" onClick={() => navigator.clipboard.writeText(reconstructionRun.processing.output_path)}>Copy</button>
                        <button type="button" className="btnSmall" aria-label="View canonical document" onClick={() => setViewer({ open: true, title: reconstructionRun.processing.output_path, content: pretty(reconstructionRun) })}>View</button>
                      </div>
                    </div>
                  </div>
                </>
              ) : null}
            </>
          );
        })()}
      </section>

      <section className="card">
        <div className="cardTitle">
          <h2>Image Understanding</h2>
          <code className="muted">existing PDF assets</code>
        </div>
        {imageError ? <div className="error">{imageError}</div> : null}
        {!imageRun ? (
          <div className="hint">Run PyMuPDF, then process the PDF's extracted images.</div>
        ) : (
          <>
            <div className="kv">
              <div className="k">document_id</div>
              <div className="v"><code>{imageRun.document_id}</code></div>
            </div>
            <div className="hitMeta">
              {imageRun.image_count} images · {imageRun.success_count} success · {imageRun.error_count} errors · {imageRun.skipped_count} skipped
            </div>
            <div className="outputs">
              <div className="outputRow">
                <div className="outMeta">
                  <div className="outName"><strong>{imageRun.output.name}</strong></div>
                  <div className="outPath"><code>{imageRun.output.relative_path}</code></div>
                </div>
                <div className="outActions">
                  <button type="button" className="btnSmall" aria-label="Copy image details path" onClick={() => navigator.clipboard.writeText(imageRun.output.relative_path)}>Copy</button>
                  <button type="button" className="btnSmall" aria-label="View image details" onClick={() => openFile(imageRun.output)}>View</button>
                </div>
              </div>
            </div>
          </>
        )}
      </section>

      <section className="card">
        <div className="cardTitle">
          <h2>Search indexed documents</h2>
          <code className="muted">/api/search</code>
        </div>
        {!docs.length ? (
          <div className="hint">Run the PyMuPDF pipeline on a PDF first (needs Ollama for embeddings).</div>
        ) : (
          <form onSubmit={runSearch}>
            <div className="toolbar">
              <select value={searchDoc} onChange={(e) => setSearchDoc(e.target.value)}>
                {docs.map((d) => (
                  <option key={d.document_id} value={d.document_id}>
                    {d.document_id} ({d.chunk_count} chunks)
                  </option>
                ))}
              </select>
              <select value={chunkType} onChange={(e) => setChunkType(e.target.value)}>
                <option value="">all types</option>
                <option value="text">text</option>
                <option value="table">tables</option>
                <option value="figure">figures</option>
              </select>
              <input
                className="searchInput"
                placeholder="Ask about text, a table value or a figure..."
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              <button className="btn" type="submit" disabled={searching || !query.trim()}>
                {searching ? "Searching..." : "Search"}
              </button>
            </div>
          </form>
        )}
        {searchError ? <div className="error">{searchError}</div> : null}
        {hits.map((h) => (
          <div className="hit" key={h.chunk_id}>
            <div className="hitMeta">
              <strong>{h.chunk_type}</strong> · page {h.page_start}
              {h.page_end !== h.page_start ? `-${h.page_end}` : ""} · score {h.score}
              {h.section ? ` · ${h.section}` : ""}
            </div>
            <pre className="hitText">{h.text}</pre>
          </div>
        ))}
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
                          <button type="button" className="btnSmall" aria-label="Copy extractor output path" onClick={() => navigator.clipboard.writeText(o.relative_path)}>
                            Copy
                          </button>
                          <button type="button" className="btnSmall" aria-label="View extractor output" onClick={() => openFile(o)}>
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
