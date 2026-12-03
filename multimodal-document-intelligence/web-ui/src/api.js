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
