/** API Service for ReRun Backend */
const isBrowser = typeof window !== "undefined";
const host = isBrowser && window.location.host ? window.location.host : "localhost:8000";
const protocol = isBrowser && window.location.protocol === "https:" ? "https:" : "http:";
const wsProtocol = isBrowser && window.location.protocol === "https:" ? "wss:" : "ws:";

const API_BASE = `${protocol}//${host}/api`;
export const WS_BASE = `${wsProtocol}//${host}/api/ws`;

async function readError(resp, fallback) {
  try {
    const body = await resp.json();
    if (body && typeof body.detail === "string") return body.detail;
  } catch {
    /* not JSON */
  }
  return fallback;
}

export async function submitTask(prompt, maxRetries = 3, networkPolicy = "DISABLED", uploadIds = []) {
  const resp = await fetch(`${API_BASE}/tasks`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt,
      max_retries: maxRetries,
      network_policy: networkPolicy,
      upload_ids: uploadIds,
    }),
  });
  if (!resp.ok) throw new Error(await readError(resp, "Failed to submit task"));
  return resp.json();
}

/** Upload limits advertised by the backend (size + accepted extensions). */
export async function fetchUploadLimits() {
  const resp = await fetch(`${API_BASE}/uploads/limits`);
  if (!resp.ok) throw new Error("Failed to load upload limits");
  return resp.json();
}

/** Uploads a data file and returns its id plus a bounded profile. */
export async function uploadDataFile(file) {
  const form = new FormData();
  form.append("file", file);
  const resp = await fetch(`${API_BASE}/uploads`, { method: "POST", body: form });
  if (!resp.ok) throw new Error(await readError(resp, "Upload failed"));
  return resp.json();
}

export function deleteUpload(uploadId) {
  return fetch(`${API_BASE}/uploads/${uploadId}`, { method: "DELETE" });
}

export async function fetchTask(taskId) {
  const resp = await fetch(`${API_BASE}/tasks/${taskId}`);
  if (!resp.ok) throw new Error("Failed to fetch task");
  return resp.json();
}

export async function fetchTasks() {
  const resp = await fetch(`${API_BASE}/tasks`);
  if (!resp.ok) throw new Error("Failed to list tasks");
  return resp.json();
}

export async function cancelTask(taskId) {
  const resp = await fetch(`${API_BASE}/tasks/${taskId}/cancel`, {
    method: "POST",
  });
  if (!resp.ok) throw new Error("Failed to cancel task");
  return resp.json();
}

export async function fetchTaskEvents(taskId) {
  const resp = await fetch(`${API_BASE}/tasks/${taskId}/events`);
  if (!resp.ok) throw new Error("Failed to fetch events");
  return resp.json();
}

export async function fetchMemory(limit = 25) {
  const resp = await fetch(`${API_BASE}/memory?limit=${limit}`);
  if (!resp.ok) throw new Error("Failed to fetch task memory");
  return resp.json();
}

export async function invalidateMemoryEntry(entryId) {
  const resp = await fetch(`${API_BASE}/memory/${entryId}/invalidate`, {
    method: "POST",
  });
  if (!resp.ok) throw new Error("Failed to invalidate memory entry");
  return resp.json();
}

export function getArtifactUrl(taskId, filename) {
  return `${API_BASE}/artifacts/${taskId}/${filename}`;
}
