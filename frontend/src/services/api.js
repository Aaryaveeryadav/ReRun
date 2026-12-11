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

/**
 * Error carrying the HTTP status and a machine-readable kind, so the UI can say
 * "backend unreachable" instead of showing a JSON parse failure.
 *
 * kind: "network"  — the request never reached a server
 *       "no-api"   — something answered, but not the ReRun API (e.g. a static
 *                    host returning index.html, so there is no backend here)
 *       "http"     — the API answered with an error status
 */
export class ApiError extends Error {
  constructor(message, status, kind = "http") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.kind = kind;
  }
}

const NO_API_MESSAGE =
  "This page is served without a ReRun backend: the API request returned HTML, " +
  "not JSON. Host the backend and set VITE_API_BASE_URL (see docs/deployment.md).";

/** Parses a JSON body, converting an HTML/empty response into a clear ApiError. */
async function parseJson(resp, fallbackError) {
  const contentType = resp.headers?.get?.("content-type") || "";
  if (!contentType.includes("json")) {
    throw new ApiError(NO_API_MESSAGE, resp.status, "no-api");
  }
  try {
    return await resp.json();
  } catch {
    throw new ApiError(fallbackError || "The backend returned malformed JSON.", resp.status, "no-api");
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

async function request(path, { method = "GET", body, signal, fallbackError, headers } = {}) {
  const mergedHeaders = { ...(headers || {}) };
  if (body) mergedHeaders["Content-Type"] = "application/json";
  let resp;
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      method,
      signal,
      headers: Object.keys(mergedHeaders).length ? mergedHeaders : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    if (err?.name === "AbortError") throw err;
    throw new ApiError(
      `Cannot reach the ReRun backend at ${API_ORIGIN}. Is it running?`,
      0,
      "network"
    );
  }
  if (!resp.ok) {
    const detail = await readError(resp, fallbackError || `Request failed (${resp.status})`);
    const kind = resp.headers?.get?.("content-type")?.includes("json") ? "http" : "no-api";
    throw new ApiError(kind === "no-api" ? NO_API_MESSAGE : detail, resp.status, kind);
  }
  if (resp.status === 204) return null;
  return parseJson(resp, fallbackError);
}

/* ------------------------------------------------------------------ system */

export async function fetchHealth(signal) {
  let resp;
  try {
    resp = await fetch(`${API_ORIGIN}/health`, { signal });
  } catch (err) {
    if (err?.name === "AbortError") throw err;
    throw new ApiError(
      `Cannot reach the ReRun backend at ${API_ORIGIN}. Is it running?`,
      0,
      "network"
    );
  }
  if (!resp.ok) throw new ApiError(`Health check failed (${resp.status})`, resp.status);
  return parseJson(resp, "Health check returned malformed JSON.");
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
    throw new ApiError(`Cannot reach the ReRun backend at ${API_ORIGIN}.`, 0, "network");
  }
  if (!resp.ok) throw new ApiError(await readError(resp, "Upload failed"), resp.status);
  return parseJson(resp, "Upload returned malformed JSON.");
}

export async function deleteUpload(uploadId) {
  const resp = await fetch(`${API_BASE}/uploads/${uploadId}`, { method: "DELETE" });
  return resp.ok;
}

/* ---------------------------------------------------------------- settings */

export function fetchProviderSettings(signal) {
  return request("/settings/provider", {
    signal,
    fallbackError: "Failed to load provider settings",
  });
}

/**
 * Applies an in-memory credential override on the backend.
 * The key travels once, in the request body, and is never stored by this page.
 */
export function saveProviderSettings({ provider, apiKey, model, baseUrl }, adminToken) {
  return request("/settings/provider", {
    method: "PUT",
    headers: { "X-Rerun-Admin-Token": adminToken || "" },
    body: {
      provider,
      api_key: apiKey || null,
      model: model || null,
      base_url: baseUrl || null,
    },
    fallbackError: "Failed to apply provider settings",
  });
}

export function resetProviderSettings(adminToken) {
  return request("/settings/provider", {
    method: "DELETE",
    headers: { "X-Rerun-Admin-Token": adminToken || "" },
    fallbackError: "Failed to reset provider settings",
  });
}

/** Makes one real, small model call to prove the credentials work. */
export function testProviderCredentials({ provider, apiKey, model, baseUrl }, adminToken) {
  return request("/settings/provider/test", {
    method: "POST",
    headers: { "X-Rerun-Admin-Token": adminToken || "" },
    body: {
      provider,
      api_key: apiKey || null,
      model: model || null,
      base_url: baseUrl || null,
    },
    fallbackError: "Credential test failed",
  });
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
