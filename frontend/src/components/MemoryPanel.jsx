import React, { useCallback, useEffect, useState } from "react";
import { fetchMemory, invalidateMemoryEntry } from "../services/api";
import { formatDateTime, relativeTime } from "../lib/pipeline";

const STATUS_TONE = {
  VALIDATED: "success",
  UNVALIDATED: "info",
  STALE: "warning",
  REJECTED: "danger",
};

export default function MemoryPanel() {
  const [entries, setEntries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchMemory({ limit: 50 });
      setEntries(data.entries || data.items || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await fetchMemory({ limit: 50 });
        if (!cancelled) setEntries(data.entries || data.items || []);
      } catch (err) {
        if (!cancelled) setError(err.message);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const invalidate = async (entryId) => {
    setBusyId(entryId);
    try {
      await invalidateMemoryEntry(entryId);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h2>Task memory</h2>
          <p>
            Solutions that passed validation are stored and reused for identical normalized tasks.
            Matches are exact — this build ships no embedding model.
          </p>
        </div>
        <button type="button" className="btn btn--ghost" onClick={load} disabled={loading}>
          Refresh
        </button>
      </div>

      {error && (
        <div className="banner banner--danger" role="alert">
          <span className="banner__icon" aria-hidden="true">
            ✕
          </span>
          <div>
            <div className="banner__title">Could not load task memory</div>
            {error}
          </div>
        </div>
      )}

      <div className="card">
        <div className="card__header">
          <div>
            <h3 className="card__title">Stored solutions</h3>
            <p className="card__subtitle">{entries.length} entries in this project scope</p>
          </div>
        </div>

        {loading ? (
          <div className="card__body stack" aria-busy="true">
            {[0, 1, 2].map((row) => (
              <div key={row} className="skeleton" style={{ height: 54 }} />
            ))}
          </div>
        ) : entries.length === 0 ? (
          <div className="state">
            <div className="state__title">No stored solutions yet</div>
            <div className="state__body">
              Run a task to completion; validated solutions are stored here and reused when the
              same normalized prompt appears again.
            </div>
          </div>
        ) : (
          <ul className="list" style={{ padding: "var(--s-4)" }}>
            {entries.map((entry) => (
              <li key={entry.id} className="list-item" style={{ alignItems: "flex-start" }}>
                <div className="list-item__main">
                  <div className="list-item__title" style={{ whiteSpace: "normal" }}>
                    {entry.prompt}
                  </div>
                  <div className="list-item__meta">
                    {entry.language} · reuses {entry.reuse_count} · failures {entry.failure_count} ·
                    stored {relativeTime(entry.created_at)} ·{" "}
                    <span title={formatDateTime(entry.created_at)}>{entry.match_type}</span>
                  </div>
                  {entry.dependencies?.length ? (
                    <div className="list-item__meta">deps: {entry.dependencies.join(", ")}</div>
                  ) : null}
                  {entry.last_failure_reason ? (
                    <div className="list-item__meta" style={{ color: "#e3b341" }}>
                      last failure: {entry.last_failure_reason}
                    </div>
                  ) : null}
                </div>
                <span className={`chip chip--${STATUS_TONE[entry.status] || ""}`}>{entry.status}</span>
                <button
                  type="button"
                  className="btn btn--danger btn--sm"
                  onClick={() => invalidate(entry.id)}
                  disabled={busyId === entry.id || entry.status === "REJECTED"}
                  title="Mark this entry unusable for future reuse"
                >
                  {busyId === entry.id ? "…" : entry.status === "REJECTED" ? "rejected" : "Reject"}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
