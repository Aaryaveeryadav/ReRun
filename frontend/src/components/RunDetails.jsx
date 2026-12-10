import React from "react";

const panelStyle = {
  padding: "20px 24px",
  marginBottom: "24px",
};

const labelStyle = {
  fontSize: "0.76rem",
  color: "var(--text-muted)",
  fontWeight: "600",
  textTransform: "uppercase",
  letterSpacing: "0.04em",
};

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function RunDetails({ uploads = [], executions = [], validationFailures = [] }) {
  const hasUploads = uploads.length > 0;
  const hasExecutions = executions.length > 0;
  const hasFailures = validationFailures.length > 0;

  if (!hasUploads && !hasExecutions && !hasFailures) return null;

  return (
    <div className="glass-panel" style={panelStyle}>
      <h3 style={{ fontSize: "1.05rem", fontWeight: "700", marginBottom: "16px" }}>
        Inputs, Runs & Verification Detail
      </h3>

      {hasUploads && (
        <div style={{ marginBottom: hasExecutions || hasFailures ? "18px" : 0 }}>
          <span style={labelStyle}>Uploaded inputs (read-only in sandbox)</span>
          <div style={{ display: "flex", flexDirection: "column", gap: "6px", marginTop: "8px" }}>
            {uploads.map((upload) => (
              <div
                key={upload.upload_id}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "6px 12px",
                  borderRadius: "var(--radius-md)",
                  background: "rgba(148, 163, 184, 0.08)",
                  fontSize: "0.85rem",
                }}
              >
                <span style={{ fontFamily: "var(--font-mono)" }}>{upload.filename}</span>
                <span style={{ display: "flex", gap: "10px", alignItems: "center" }}>
                  <span style={{ color: "var(--text-muted)" }}>{formatBytes(upload.size_bytes)}</span>
                  <span
                    style={{
                      fontSize: "0.72rem",
                      fontWeight: "700",
                      color: "#38bdf8",
                      border: "1px solid rgba(56, 189, 248, 0.4)",
                      background: "rgba(56, 189, 248, 0.12)",
                      borderRadius: "9999px",
                      padding: "2px 8px",
                    }}
                  >
                    :ro
                  </span>
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {hasExecutions && (
        <div style={{ marginBottom: hasFailures ? "18px" : 0 }}>
          <span style={labelStyle}>Sandbox executions</span>
          <div style={{ display: "flex", flexDirection: "column", gap: "8px", marginTop: "8px" }}>
            {executions.map((run) => {
              const clean = run.exit_code === 0 && !run.timeout && !run.oom_killed;
              return (
                <div
                  key={run.attempt}
                  style={{
                    border: "1px solid rgba(148, 163, 184, 0.18)",
                    borderRadius: "var(--radius-md)",
                    padding: "10px 12px",
                    fontSize: "0.84rem",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", gap: "12px" }}>
                    <span style={{ fontWeight: "700" }}>Attempt {run.attempt}</span>
                    <span style={{ display: "flex", gap: "10px", color: "var(--text-muted)" }}>
                      <span style={{ color: clean ? "#34d399" : "#fb7185" }}>
                        exit {run.exit_code}
                      </span>
                      <span>{Math.round(run.duration_ms)} ms</span>
                      {run.timeout && <span style={{ color: "#fbbf24" }}>timeout</span>}
                      {run.oom_killed && <span style={{ color: "#fbbf24" }}>OOM</span>}
                    </span>
                  </div>
                  {run.stderr_excerpt && (
                    <pre
                      style={{
                        marginTop: "8px",
                        marginBottom: 0,
                        padding: "8px 10px",
                        borderRadius: "var(--radius-sm, 6px)",
                        background: "rgba(244, 63, 94, 0.08)",
                        color: "#fecdd3",
                        fontSize: "0.76rem",
                        whiteSpace: "pre-wrap",
                        maxHeight: "140px",
                        overflow: "auto",
                      }}
                    >
                      {run.stderr_excerpt}
                    </pre>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {hasFailures && (
        <div>
          <span style={labelStyle}>Why verification did not pass</span>
          <ul style={{ margin: "8px 0 0", paddingLeft: "18px", color: "#fecdd3", fontSize: "0.84rem" }}>
            {validationFailures.map((failure, index) => (
              <li key={index} style={{ marginBottom: "4px" }}>{failure}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
