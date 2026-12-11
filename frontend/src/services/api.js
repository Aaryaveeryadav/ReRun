/**
 * API client for the ReRun backend.
 *
 * The base URL is derived from the page origin by default so the Vite dev
 * proxy and single-origin deployments work with no configuration. A deployment
 * that hosts the UI separately (e.g. Vercel + a backend elsewhere) sets
 * VITE_API_BASE_URL / VITE_WS_BASE_URL at build time.
 */
const explicitApiBase = import.meta.env?.VITE_API_BASE_URL?.replace(/\/$/, "");

function deriveBase() {
  if (explicitApiBase) return explicitApiBase;
  if (typeof window === "undefined" || !window.location?.host) {
    return "http://localhost:8000";
  }
  const protocol = window.location.protocol === "https:" ? "https:" : "http:";
  return `${protocol}//${window.location.host}`;
}

export const API_ORIGIN = deriveBase();
export const API_BASE = `${API_ORIGIN}/api`;
export const WS_BASE = `${(import.meta.env?.VITE_WS_BASE_URL || API_ORIGIN).replace(
  /^http/,
  "ws"
)}/api/ws`;

/** Error carrying the HTTP status so callers can distinguish 404 from 500. */
export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function readError(resp, fallback) {
  try {
    const body = await resp.json();
    if (body && typeof body.detail === "string") return body.detail;
    if (body && Array.isArray(body.detail) && body.detail[0]?.msg) {
      return body.detail[0].msg;
    }
  } catch {
    /* response was not JSON */
  }
  return fallback;
}

async function request(path, { method = "GET", body, signal, fallbackError } = {}) {
  let resp;
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      method,
      signal,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    if (err?.name === "AbortError") throw err;
    throw new ApiError(
      `Cannot reach the ReRun backend at ${API_ORIGIN}. Is it running?`,
      0
    );
  }
  if (!resp.ok) {
    throw new ApiError(await readError(resp, fallbackError || `Request failed (${resp.status})`), resp.status);
  }
  if (resp.status === 204) return null;
  return resp.json();
}

/* ------------------------------------------------------------------ system */

export function fetchHealth(signal) {
  return fetch(`${API_ORIGIN}/health`, { signal }).then(async (resp) => {
    if (!resp.ok) throw new ApiError(`Health check failed (${resp.status})`, resp.status);
    return resp.json();
  });
}

export function fetchBenchmark(signal) {
  return request("/benchmark", { signal, fallbackError: "Benchmark report unavailable" });
}

/* ------------------------------------------------------------------- tasks */

export function submitTask(prompt, maxRetries = 3, networkPolicy = "DISABLED", uploadIds = []) {
  return request("/tasks", {
    method: "POST",
    body: {
      prompt,
      max_retries: maxRetries,
      network_policy: networkPolicy,
      upload_ids: uploadIds,
    },
    fallbackError: "Failed to submit task",
  });
}

export function fetchTask(taskId, signal) {
  return request(`/tasks/${taskId}`, { signal, fallbackError: "Failed to fetch task" });
}

export function fetchTasks(limit = 20, signal) {
  return request(`/tasks?limit=${limit}`, { signal, fallbackError: "Failed to list tasks" });
}

export function cancelTask(taskId) {
  return request(`/tasks/${taskId}/cancel`, {
    method: "POST",
    fallbackError: "Failed to cancel task",
  });
}

export function fetchTaskEvents(taskId, signal) {
  return request(`/tasks/${taskId}/events`, {
    signal,
    fallbackError: "Failed to fetch task events",
  });
}

export function taskStreamUrl(taskId) {
  return `${WS_BASE}/tasks/${taskId}`;
}

/* ----------------------------------------------------------------- uploads */

export function fetchUploadLimits(signal) {
  return request("/uploads/limits", { signal, fallbackError: "Failed to load upload limits" });
}

export async function uploadDataFile(file) {
  const form = new FormData();
  form.append("file", file);
  let resp;
  try {
    resp = await fetch(`${API_BASE}/uploads`, { method: "POST", body: form });
  } catch {
    throw new ApiError(`Cannot reach the ReRun backend at ${API_ORIGIN}.`, 0);
  }
  if (!resp.ok) throw new ApiError(await readError(resp, "Upload failed"), resp.status);
  return resp.json();
}

export async function deleteUpload(uploadId) {
  const resp = await fetch(`${API_BASE}/uploads/${uploadId}`, { method: "DELETE" });
  return resp.ok;
}

/* ------------------------------------------------------------------ memory */

export function fetchMemory({ limit = 25, offset = 0, status } = {}, signal) {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (status) params.set("status", status);
  return request(`/memory?${params}`, { signal, fallbackError: "Failed to load task memory" });
}

export function invalidateMemoryEntry(entryId) {
  return request(`/memory/${entryId}/invalidate`, {
    method: "POST",
    fallbackError: "Failed to invalidate memory entry",
  });
}

/* --------------------------------------------------------------- artifacts */

export function getArtifactUrl(taskId, filename) {
  return `${API_BASE}/artifacts/${taskId}/${encodeURIComponent(filename)}`;
}

export const artifactIsImage = (artifact) =>
  artifact?.file_type?.startsWith("image/") || /\.(png|jpe?g|gif|webp|svg)$/i.test(artifact?.filename || "");
