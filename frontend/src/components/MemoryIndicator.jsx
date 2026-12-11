import React from "react";

/** How the current solution was obtained: reused from memory, regenerated, or new. */
export default function MemoryIndicator({ memory, reused }) {
  if (!memory) return null;

  if (memory.reuse_failed) {
    return (
      <div className="banner banner--warning" role="note">
        <span className="banner__icon" aria-hidden="true">
          ⚠
        </span>
        <div>
          <div className="banner__title">Memory entry failed re-verification — marked stale</div>
          Entry <code className="mono">{String(memory.entry_id || "").slice(0, 8)}</code> was
          discarded{memory.stale_outcome ? ` (${memory.stale_outcome})` : ""} and the task fell back
          to normal generation. Stale code is never returned as a verified solution.
        </div>
      </div>
    );
  }

  if (reused || memory.reuse_succeeded) {
    const tokens =
      memory.tokens_saved_estimate !== null && memory.tokens_saved_estimate !== undefined
        ? `~${memory.tokens_saved_estimate.toLocaleString()} tokens saved`
        : "token savings not reported by provider";
    return (
      <div className="banner banner--info" role="note">
        <span className="banner__icon" aria-hidden="true">
          ⟲
        </span>
        <div>
          <div className="banner__title">Solution reused from task memory</div>
          Entry <code className="mono">{String(memory.entry_id || "").slice(0, 8)}</code> was
          re-verified in the sandbox before reuse · {tokens}
        </div>
      </div>
    );
  }

  if (memory.stored_entry_id) {
    return (
      <div className="banner banner--success" role="note">
        <span className="banner__icon" aria-hidden="true">
          ✓
        </span>
        <div>
          <div className="banner__title">Stored for reuse</div>
          This validated solution is now in task memory for future tasks with the same normalized
          prompt.
        </div>
      </div>
    );
  }

  return null;
}
