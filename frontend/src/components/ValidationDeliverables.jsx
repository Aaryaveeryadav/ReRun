import React from "react";
import { artifactIsImage, getArtifactUrl } from "../services/api";
import { formatBytes, isTerminalState } from "../lib/pipeline";

function ArtifactCard({ artifact, taskId }) {
  const url = getArtifactUrl(taskId, artifact.filename);
  const isImage = artifactIsImage(artifact);
  return (
    <a className="artifact" href={url} target="_blank" rel="noreferrer">
      <div className={`artifact__thumb${isImage ? "" : " artifact__thumb--generic"}`}>
        {isImage ? (
          <img src={url} alt={`Preview of ${artifact.filename}`} loading="lazy" />
        ) : (
          (artifact.filename.split(".").pop() || "file").toUpperCase()
        )}
      </div>
      <div className="artifact__meta">
        <div className="artifact__name" title={artifact.filename}>
          {artifact.filename}
        </div>
        <div className="artifact__size">
          {formatBytes(artifact.file_size_bytes)} · download
        </div>
      </div>
    </a>
  );
}

export default function ValidationDeliverables({ taskId, task }) {
  const state = task?.state;
  const artifacts = task?.artifacts || [];
  const failures = task?.validation_failures || [];
  const passed = task?.validation_passed;
  const score = task?.validation_score;
  const finished = isTerminalState(state);
  const falseSuccess = state === "COMPLETED" && passed === false;

  let tone = "";
  let label = "not run";
  if (passed === true) {
    tone = "success";
    label = "validation passed";
  } else if (falseSuccess) {
    tone = "warning";
    label = "false success detected";
  } else if (finished) {
    tone = "danger";
    label = "validation failed";
  } else {
    tone = "";
    label = "pending";
  }

  return (
    <section className="card" aria-labelledby="validation-title">
      <div className="card__header">
        <div>
          <h2 id="validation-title" className="card__title">
            Validation & deliverables
          </h2>
          <p className="card__subtitle">
            Exit code 0 is not success: the validator checks the requested files exist and are
            genuine.
          </p>
        </div>
        <span className={`chip ${tone ? `chip--${tone}` : ""} spacer`}>
          <span className="chip__dot" aria-hidden="true" />
          {label}
        </span>
      </div>

      <div className="card__body stack">
        {falseSuccess && (
          <div className="banner banner--warning" role="alert">
            <span className="banner__icon" aria-hidden="true">
              ⚠
            </span>
            <div>
              <div className="banner__title">Execution succeeded, the task did not</div>
              The program exited without error but the deliverables failed verification. This run is
              not reported as a success.
            </div>
          </div>
        )}

        {!finished && (
          <p className="hint">
            Validation runs after the sandbox finishes. Results appear here automatically.
          </p>
        )}

        {typeof score === "number" && (
          <div>
            <div className="row row--between">
              <span className="label" style={{ margin: 0 }}>
                Verification score
              </span>
              <span className="mono muted">{Math.round(score * 100)}%</span>
            </div>
            <div className="meter">
              <div
                className="meter__fill"
                style={{
                  width: `${Math.max(0, Math.min(1, score)) * 100}%`,
                  background: passed ? "var(--success)" : "var(--warning)",
                }}
              />
            </div>
          </div>
        )}

        {failures.length > 0 && (
          <div>
            <span className="label">Why verification failed</span>
            <ul className="list" style={{ marginTop: "var(--s-2)" }}>
              {failures.map((failure, index) => (
                <li key={index} className="list-item" style={{ alignItems: "flex-start" }}>
                  <span aria-hidden="true" style={{ color: "var(--danger)" }}>
                    ✕
                  </span>
                  <span style={{ fontSize: "var(--text-sm)" }}>{String(failure)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div>
          <span className="label">Artifacts ({artifacts.length})</span>
          {artifacts.length ? (
            <div className="artifact-grid" style={{ marginTop: "var(--s-2)" }}>
              {artifacts.map((artifact) => (
                <ArtifactCard key={artifact.filename} artifact={artifact} taskId={taskId} />
              ))}
            </div>
          ) : (
            <p className="hint" style={{ marginTop: "var(--s-2)" }}>
              {finished
                ? "This task produced no files."
                : "Files produced by the sandbox appear here."}
            </p>
          )}
        </div>
      </div>
    </section>
  );
}
