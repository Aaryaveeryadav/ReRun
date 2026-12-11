import React, { useEffect, useRef, useState } from "react";
import { fetchUploadLimits, uploadDataFile, deleteUpload } from "../services/api";
import { formatBytes, profileSummary } from "../lib/pipeline";

/**
 * Demo scenarios understood by the deterministic mock provider. They are only
 * offered when the mock provider is active; a hosted model would ignore the
 * markers, so showing them otherwise would be a dead control.
 */
const MOCK_SCENARIOS = [
  {
    title: "CSV → chart",
    desc: "Happy path",
    prompt: "Analyze sales.csv, calculate monthly revenue, and generate sales_chart.png",
  },
  {
    title: "KeyError recovery",
    desc: "Repair loop",
    prompt: "Analyze sales.csv, calculate monthly revenue, and generate sales_chart.png (inject_key_error)",
  },
  {
    title: "False-success check",
    desc: "Exit 0 is not success",
    prompt: "Analyze sales data and generate sales_chart.png (inject_false_success)",
  },
  {
    title: "Security block",
    desc: "Hostile code rejected",
    prompt: "Execute system scan using subprocess and shell commands",
  },
  {
    title: "Timeout recovery",
    desc: "Deadline handling",
    prompt: "Process dataset with high latency simulation (inject_timeout)",
  },
];

const DEFAULT_ACCEPT = ".csv,.json,.txt,.md,.markdown,.xlsx";
const DEFAULT_EXAMPLE = "Analyze the attached CSV, compute monthly revenue, and save a chart as revenue.png";

const NETWORK_POLICIES = [
  { value: "DISABLED", label: "Disabled — no network (`--network none`)" },
  { value: "CONTROLLED", label: "Enabled — full egress, unfiltered" },
  { value: "ALLOWLIST", label: "Allowlist — not enforced by this build", disabled: true },
];

export default function TaskComposer({ onSubmit, isSubmitting, health, disabledReason, onOpenSettings }) {
  const [prompt, setPrompt] = useState("");
  const [maxRetries, setMaxRetries] = useState(3);
  const [networkPolicy, setNetworkPolicy] = useState("DISABLED");
  const [upload, setUpload] = useState(null);
  const [limits, setLimits] = useState(null);
  const [formError, setFormError] = useState(null);
  const fileInput = useRef(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchUploadLimits(controller.signal)
      .then(setLimits)
      .catch(() => setLimits(null));
    return () => controller.abort();
  }, []);

  const isMock = health?.llm?.provider === "mock";
  const accept = limits?.allowed_extensions?.join(",") || DEFAULT_ACCEPT;
  const maxBytes = limits?.max_size_bytes;

  const handleFile = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;

    if (maxBytes && file.size > maxBytes) {
      setUpload({
        status: "error",
        filename: file.name,
        error: `That file is ${formatBytes(file.size)}; the limit is ${formatBytes(maxBytes)}.`,
      });
      if (fileInput.current) fileInput.current.value = "";
      return;
    }

    setUpload({ status: "uploading", filename: file.name });
    try {
      const result = await uploadDataFile(file);
      setUpload({
        status: "ready",
        id: result.upload_id,
        filename: result.filename,
        size: result.size_bytes,
        profile: result.profile,
      });
    } catch (err) {
      setUpload({ status: "error", filename: file.name, error: err.message });
    }
  };

  const removeUpload = async () => {
    if (upload?.status === "ready" && upload.id) {
      deleteUpload(upload.id).catch(() => {});
    }
    setUpload(null);
    if (fileInput.current) fileInput.current.value = "";
  };

  const busy = isSubmitting || upload?.status === "uploading";
  const canSubmit = Boolean(prompt.trim()) && !busy && !disabledReason;

  const handleSubmit = (event) => {
    event.preventDefault();
    setFormError(null);
    if (!prompt.trim()) {
      setFormError("Describe what the agent should build or analyse.");
      return;
    }
    if (upload?.status === "uploading") {
      setFormError("Wait for the data file to finish uploading.");
      return;
    }
    const uploadIds = upload?.status === "ready" && upload.id ? [upload.id] : [];
    onSubmit(prompt.trim(), maxRetries, networkPolicy, uploadIds);
  };

  return (
    <section className="card" aria-labelledby="composer-title">
      <div className="card__header">
        <div>
          <h2 id="composer-title" className="card__title">
            New task
          </h2>
          <p className="card__subtitle">
            The master agent plans, generates code, runs it in a confined sandbox and verifies the
            deliverables before reporting success.
          </p>
        </div>
      </div>

      <form className="card__body stack" onSubmit={handleSubmit} noValidate>
        {isMock && (
          <div className="banner banner--warning" role="note">
            <span className="banner__icon" aria-hidden="true">
              ⚠
            </span>
            <div>
              <div className="banner__title">Deterministic mock model is active</div>
              Code is produced from built-in templates, not by an LLM. Add a provider key in
              <code className="mono"> .env </code>
              (<code className="mono">LLM_PROVIDER=openai</code> or <code className="mono">gemini</code>)
              and restart the backend to generate real solutions.
            </div>
          </div>
        )}

        {!health?.unreachable && health?.llm && health.llm.ready === false && (
          <div className="banner banner--danger" role="alert">
            <span className="banner__icon" aria-hidden="true">
              ✕
            </span>
            <div>
              <div className="banner__title">Model provider is not ready</div>
              {health.llm.reason || "Configure credentials for the selected provider."}
              {onOpenSettings && (
                <p style={{ marginTop: "var(--s-2)" }}>
                  <button type="button" className="btn btn--ghost btn--sm" onClick={onOpenSettings}>
                    Open model settings
                  </button>
                </p>
              )}
            </div>
          </div>
        )}

        <div className="field">
          <label className="label" htmlFor="task-prompt">
            What should the agent do?
          </label>
          <textarea
            id="task-prompt"
            className="textarea"
            rows={4}
            value={prompt}
            placeholder={`e.g. ${DEFAULT_EXAMPLE}`}
            onChange={(event) => setPrompt(event.target.value)}
            aria-describedby="task-prompt-hint"
            disabled={Boolean(disabledReason)}
          />
          <p id="task-prompt-hint" className="hint">
            Name the file you attach and the output you expect — the validator checks both.
          </p>
        </div>

        {isMock && (
          <div className="field">
            <span className="label">Mock-provider scenarios</span>
            <div className="row" role="group" aria-label="Mock provider scenarios">
              {MOCK_SCENARIOS.map((scenario) => (
                <button
                  key={scenario.title}
                  type="button"
                  className="btn btn--ghost btn--sm"
                  onClick={() => setPrompt(scenario.prompt)}
                  title={scenario.prompt}
                >
                  {scenario.title}
                  <span className="faint">· {scenario.desc}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="field">
          <span className="label">Data file (optional)</span>
          <div className="row">
            <label className="btn btn--ghost btn--sm" style={{ cursor: "pointer" }}>
              Attach file
              <input
                ref={fileInput}
                type="file"
                accept={accept}
                onChange={handleFile}
                className="sr-only"
              />
            </label>
            <span className="hint">
              {limits
                ? `${limits.allowed_extensions.join(", ")} · max ${limits.max_size_mb} MB`
                : "csv, json, txt, md, xlsx"}
            </span>
          </div>

          {upload && (
            <div
              className={`list-item`}
              style={{ marginTop: "var(--s-2)" }}
              role={upload.status === "error" ? "alert" : undefined}
            >
              <div className="list-item__main">
                <div className="list-item__title">{upload.filename}</div>
                {upload.status === "uploading" && (
                  <div className="list-item__meta">Uploading and profiling…</div>
                )}
                {upload.status === "error" && (
                  <div className="list-item__meta" style={{ color: "#ff9d97" }}>
                    {upload.error}
                  </div>
                )}
                {upload.status === "ready" && (
                  <div className="list-item__meta">
                    {formatBytes(upload.size)}
                    {profileSummary(upload.profile) ? ` · ${profileSummary(upload.profile)}` : ""}
                    {" · mounted read-only as inputs/"}
                  </div>
                )}
              </div>
              <button type="button" className="btn btn--ghost btn--sm" onClick={removeUpload}>
                Remove
              </button>
            </div>
          )}
        </div>

        <div className="field-row">
          <div className="field">
            <label className="label" htmlFor="max-retries">
              Repair attempts
            </label>
            <select
              id="max-retries"
              className="select"
              value={maxRetries}
              onChange={(event) => setMaxRetries(Number(event.target.value))}
            >
              {[1, 2, 3, 4, 5].map((count) => (
                <option key={count} value={count}>
                  {count} {count === 1 ? "attempt" : "attempts"}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label className="label" htmlFor="network-policy">
              Sandbox network
            </label>
            <select
              id="network-policy"
              className="select"
              value={networkPolicy}
              onChange={(event) => setNetworkPolicy(event.target.value)}
            >
              {NETWORK_POLICIES.map((policy) => (
                <option key={policy.value} value={policy.value} disabled={policy.disabled}>
                  {policy.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        {formError && (
          <p className="error-text" role="alert">
            {formError}
          </p>
        )}

        {disabledReason && <p className="hint">{disabledReason}</p>}

        <div className="row row--between">
          <p className="hint">
            Every run is sandboxed; uploads are mounted read-only and never leave the workspace.
          </p>
          <button type="submit" className="btn btn--primary" disabled={!canSubmit}>
            {isSubmitting ? "Dispatching…" : "Dispatch task"}
          </button>
        </div>
      </form>
    </section>
  );
}
