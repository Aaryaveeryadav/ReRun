import React from "react";
import { formatBytes, formatDuration } from "../lib/pipeline";

/** Inputs and sandbox runs for the selected task — all values come from the API. */
export default function RunDetails({ uploads = [], executions = [] }) {
  if (!uploads.length && !executions.length) return null;

  return (
    <section className="card" aria-labelledby="runs-title">
      <div className="card__header">
        <div>
          <h2 id="runs-title" className="card__title">
            Inputs &amp; runs
          </h2>
          <p className="card__subtitle">Attached data (read-only in the sandbox) and every attempt.</p>
        </div>
      </div>

      <div className="card__body stack">
        {uploads.length > 0 && (
          <div>
            <span className="label">Uploaded inputs</span>
            <ul className="list" style={{ marginTop: "var(--s-2)" }}>
              {uploads.map((upload) => (
                <li key={upload.upload_id} className="list-item">
                  <span aria-hidden="true" className="mono faint">
                    ▤
                  </span>
                  <div className="list-item__main">
                    <div className="list-item__title">{upload.filename}</div>
                    <div className="list-item__meta">{formatBytes(upload.size_bytes)}</div>
                  </div>
                  <span className="chip chip--info" title="Mounted read-only inside the sandbox">
                    read-only
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {executions.length > 0 && (
          <div>
            <span className="label">Sandbox executions</span>
            <ul className="list" style={{ marginTop: "var(--s-2)" }}>
              {executions.map((run) => {
                const clean = run.exit_code === 0 && !run.timeout && !run.oom_killed;
                return (
                  <li key={`${run.attempt}-${run.exit_code}`} className="list-item" style={{ alignItems: "flex-start" }}>
                    <div className="list-item__main">
                      <div className="row" style={{ gap: "var(--s-3)" }}>
                        <span className="list-item__title" style={{ whiteSpace: "normal" }}>
                          Attempt {run.attempt}
                        </span>
                        <span className={`chip ${clean ? "chip--success" : "chip--danger"}`}>
                          exit {run.exit_code}
                        </span>
                        <span className="faint">{formatDuration((run.duration_ms || 0) / 1000)}</span>
                        {run.timeout && <span className="chip chip--warning">timeout</span>}
                        {run.oom_killed && <span className="chip chip--warning">out of memory</span>}
                      </div>
                      {run.stderr_excerpt && (
                        <pre
                          className="mono"
                          style={{
                            marginTop: "var(--s-2)",
                            padding: "var(--s-2)",
                            background: "var(--bg)",
                            border: "1px solid var(--border)",
                            borderRadius: "var(--radius-sm)",
                            color: "#ffc9c4",
                            fontSize: "var(--text-xs)",
                            whiteSpace: "pre-wrap",
                            maxHeight: 140,
                            overflow: "auto",
                          }}
                        >
                          {run.stderr_excerpt}
                        </pre>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
