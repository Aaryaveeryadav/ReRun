import React, { useEffect, useMemo, useRef, useState } from "react";
import { describeEventDetails, eventTone, formatClock } from "../lib/pipeline";

/** Readable execution trace: searchable, filterable, copyable. */
export default function LiveLogs({ events = [], streamState }) {
  const [query, setQuery] = useState("");
  const [onlyProblems, setOnlyProblems] = useState(false);
  const [autoScroll, setAutoScroll] = useState(true);
  const [copied, setCopied] = useState(false);
  const listRef = useRef(null);

  const rows = useMemo(
    () =>
      events.map((event) => ({
        type: event.type || event.event_type || "event",
        agent: event.agent || event.agent_name || "system",
        timestamp: event.timestamp,
        tone: eventTone(event.type || event.event_type || ""),
        detail: describeEventDetails(event.details || event.data || {}),
      })),
    [events]
  );

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return rows.filter((row) => {
      if (onlyProblems && !["danger", "warning"].includes(row.tone)) return false;
      if (!needle) return true;
      return `${row.type} ${row.agent} ${row.detail}`.toLowerCase().includes(needle);
    });
  }, [rows, query, onlyProblems]);

  useEffect(() => {
    if (!autoScroll || !listRef.current) return;
    listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [filtered.length, autoScroll]);

  const copyTrace = async () => {
    const text = filtered
      .map((row) => `${formatClock(row.timestamp)} [${row.agent}] ${row.type}: ${row.detail}`)
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  const latest = filtered[filtered.length - 1];

  return (
    <div>
      <div className="row" style={{ marginBottom: "var(--s-3)" }}>
        <input
          type="search"
          className="input"
          style={{ maxWidth: 220 }}
          placeholder="Filter trace…"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          aria-label="Filter trace events"
        />
        <label className="row" style={{ gap: 6, fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
          <input
            type="checkbox"
            checked={onlyProblems}
            onChange={(event) => setOnlyProblems(event.target.checked)}
          />
          problems only
        </label>
        <label className="row" style={{ gap: 6, fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
          <input
            type="checkbox"
            checked={autoScroll}
            onChange={(event) => setAutoScroll(event.target.checked)}
          />
          follow
        </label>
        <span className="spacer" />
        <span className="faint" style={{ fontSize: "var(--text-xs)" }}>
          {filtered.length} / {rows.length}
        </span>
        <button
          type="button"
          className="btn btn--ghost btn--sm"
          onClick={copyTrace}
          disabled={!filtered.length}
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </div>

      <div className="logs" ref={listRef} role="log" aria-label="Execution trace">
        {filtered.length === 0 ? (
          <div className="state" style={{ padding: "var(--s-5)" }}>
            <div className="state__title">No events yet</div>
            <div className="state__body">
              {rows.length
                ? "No event matches the current filter."
                : streamState === "polling"
                  ? "The live socket is unavailable; the view is polling the task endpoint."
                  : "Events appear here as the orchestrator moves through the pipeline."}
            </div>
          </div>
        ) : (
          filtered.map((row, index) => (
            <div key={`${row.timestamp}-${index}`} className="log-row" data-tone={row.tone}>
              <span className="log-row__time">{formatClock(row.timestamp)}</span>
              <span className="log-row__type">{row.type}</span>
              <span className="log-row__body">
                <span className="log-row__agent">[{row.agent}]</span>
                {row.detail || "—"}
              </span>
            </div>
          ))
        )}
      </div>

      <p className="sr-only" role="status" aria-live="polite">
        {latest ? `Latest event: ${latest.type} — ${latest.detail}` : "No events"}
      </p>
    </div>
  );
}
