const DEFAULT_API_BASE = "http://localhost:8000";

export function apiBase() {
  return import.meta.env.VITE_API_BASE || DEFAULT_API_BASE;
}

export async function processPdf(toolId, file) {
  const form = new FormData();
  form.append("file", file);

  const res = await fetch(`${apiBase()}/api/process/${toolId}`, {
    method: "POST",
    body: form
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.detail || `Request failed (${res.status})`;
    throw new Error(msg);
  }

  return data;
}

export async function processImages(layoutRelativePath, overwrite = true) {
  const url = new URL(`${apiBase()}/api/process-images`);
  url.searchParams.set("layout_relative_path", layoutRelativePath);
  url.searchParams.set("overwrite", String(overwrite));

  const res = await fetch(url.toString(), { method: "POST" });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.detail || `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data;
}

export async function reconstructDocument(documentId) {
  const res = await fetch(`${apiBase()}/api/reconstruct/${encodeURIComponent(documentId)}`, {
    method: "POST"
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.detail || `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data;
}

export async function buildTextIndex(documentId) {
  const res = await fetch(
    `${apiBase()}/api/build-text-index/${encodeURIComponent(documentId)}`,
    { method: "POST" }
  );
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.detail || `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data;
}

export async function fetchResult(relativePath) {
  const url = new URL(`${apiBase()}/api/result`);
  url.searchParams.set("relative_path", relativePath);

  const res = await fetch(url.toString());
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.detail || `Request failed (${res.status})`;
    throw new Error(msg);
  }

  return data;
}

export async function listDocuments() {
  const res = await fetch(`${apiBase()}/api/documents`);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.detail || `Request failed (${res.status})`);
  return data.documents || [];
}

export async function searchDocument(documentId, query, k = 5, chunkType = "") {
  const url = new URL(`${apiBase()}/api/search`);
  url.searchParams.set("document_id", documentId);
  url.searchParams.set("q", query);
  url.searchParams.set("k", String(k));
  if (chunkType) url.searchParams.set("chunk_type", chunkType);

  const res = await fetch(url.toString());
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.detail || `Request failed (${res.status})`);
  return data.results || [];
}
