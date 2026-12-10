import React from "react";

/**
 * Shows how the current task's solution was obtained:
 *  - reused from persistent task memory (validated + re-verified)
 *  - new generation that was then stored for future reuse
 *  - a memory entry that failed re-verification and was marked stale
 */
export default function MemoryIndicator({ memory, reused }) {
  if (!memory) return null;

  const tokenLabel =
    memory.tokens_saved_estimate !== null && memory.tokens_saved_estimate !== undefined
      ? `~${memory.tokens_saved_estimate.toLocaleString()} tokens saved`
      : "Token savings unavailable (provider reports no usage)";

  if (memory.reuse_failed) {
    return (
      <div
        className="glass-panel"
        style={{
          padding: "12px 18px",
          marginBottom: "20px",
          display: "flex",
          alignItems: "flex-start",
          gap: "12px",
          borderLeft: "3px solid #f59e0b",
          background: "rgba(245, 158, 11, 0.08)",
        }}
      >
        <span style={{ fontSize: "1.05rem" }}>🧠</span>
        <div style={{ flex: 1 }}>
          <div style={{ fontWeight: "700", fontSize: "0.86rem", color: "#fbbf24" }}>
            Memory entry failed re-verification — marked stale
          </div>
          <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "3px" }}>
            Entry <code>{String(memory.entry_id || "").slice(0, 8)}</code> was discarded
            {memory.stale_outcome ? ` (${memory.stale_outcome})` : ""} and the task fell back to
            normal generation. Stale code is never returned as a verified solution.
          </div>
        </div>
        <span
          style={{
            fontSize: "0.68rem",
            fontWeight: "800",
            letterSpacing: "0.06em",
            color: "#fbbf24",
            border: "1px solid rgba(245,158,11,0.45)",
            borderRadius: "9999px",
            padding: "3px 10px",
            whiteSpace: "nowrap",
          }}
        >
          REGENERATED
        </span>
      </div>
    );
  }

  if (reused || memory.reuse_succeeded) {
    return (
      <div
        className="glass-panel"
        style={{
          padding: "12px 18px",
          marginBottom: "20px",
          display: "flex",
          alignItems: "flex-start",
          gap: "12px",
          borderLeft: "3px solid #10b981",
          background: "rgba(16, 185, 129, 0.08)",
        }}
      >
        <span style={{ fontSize: "1.05rem" }}>🧠</span>
        <div style={{ flex: 1 }}>
          <div style={{ fontWeight: "700", fontSize: "0.86rem", color: "#34d399" }}>
            Reused a previously validated solution from task memory
          </div>
          <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "3px" }}>
            Match: <strong>{memory.match_type || "exact"}</strong> · Entry{" "}
            <code>{String(memory.entry_id || "").slice(0, 8)}</code> · planner and coding agent
            skipped, then re-verified through security, sandbox and task validation · {tokenLabel}
          </div>
        </div>
        <span
          style={{
            fontSize: "0.68rem",
            fontWeight: "800",
            letterSpacing: "0.06em",
            color: "#34d399",
            border: "1px solid rgba(16,185,129,0.45)",
            borderRadius: "9999px",
            padding: "3px 10px",
            whiteSpace: "nowrap",
          }}
        >
          REUSED
        </span>
      </div>
    );
  }

  if (memory.stored_entry_id) {
    return (
      <div
        className="glass-panel"
        style={{
          padding: "12px 18px",
          marginBottom: "20px",
          display: "flex",
          alignItems: "flex-start",
          gap: "12px",
          borderLeft: "3px solid #6366f1",
          background: "rgba(99, 102, 241, 0.08)",
        }}
      >
        <span style={{ fontSize: "1.05rem" }}>💾</span>
        <div style={{ flex: 1 }}>
          <div style={{ fontWeight: "700", fontSize: "0.86rem", color: "#a5b4fc" }}>
            Newly generated solution saved to task memory
          </div>
          <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "3px" }}>
            Entry <code>{String(memory.stored_entry_id).slice(0, 8)}</code> · identical future tasks
            in a compatible project/environment context will skip planning and generation.
          </div>
        </div>
        <span
          style={{
            fontSize: "0.68rem",
            fontWeight: "800",
            letterSpacing: "0.06em",
            color: "#a5b4fc",
            border: "1px solid rgba(99,102,241,0.45)",
            borderRadius: "9999px",
            padding: "3px 10px",
            whiteSpace: "nowrap",
          }}
        >
          GENERATED
        </span>
      </div>
    );
  }

  return (
    <div
      className="glass-panel"
      style={{
        padding: "10px 18px",
        marginBottom: "20px",
        fontSize: "0.78rem",
        color: "var(--text-muted)",
        borderLeft: "3px solid rgba(148, 163, 184, 0.4)",
      }}
    >
      🧠 No reusable solution in memory for this task — generated from scratch.
    </div>
  );
}
