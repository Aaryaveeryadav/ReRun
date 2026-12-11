import React, { useEffect, useState } from "react";
import { fetchBenchmark } from "../services/api";
import { formatDateTime } from "../lib/pipeline";

const SYSTEM_LABELS = {
  Baseline_A: "Baseline A — one-shot",
  Baseline_B: "Baseline B — retry with reflection",
  ReRun: "ReRun — full system",
};

function MetricRow({ label, value, suffix = "%" }) {
  return (
    <div className="row row--between" style={{ padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
      <span className="muted" style={{ fontSize: "var(--text-sm)" }}>
        {label}
      </span>
      <span className="mono">
        {value === null || value === undefined ? "—" : `${value}${suffix}`}
      </span>
    </div>
  );
}

export default function BenchmarkPanel() {
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = () => {
    setLoading(true);
    setError(null);
    fetchBenchmark()
      .then(setReport)
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await fetchBenchmark();
        if (!cancelled) setReport(data);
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

  const metrics = report?.metrics || {};
  const systems = Object.keys(metrics);

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h2>Benchmark</h2>
          <p>
            Measured results from <code className="mono">evaluation/runner.py</code>. Numbers are read
            from the generated report — nothing here is illustrative.
          </p>
        </div>
        <button type="button" className="btn btn--ghost" onClick={load} disabled={loading}>
          Reload
        </button>
      </div>

      {loading && (
        <div className="card card__body stack" aria-busy="true">
          <div className="skeleton" style={{ width: "40%" }} />
          <div className="skeleton" style={{ height: 120 }} />
        </div>
      )}

      {!loading && error && (
        <div className="card">
          <div className="state">
            <div className="state__title">Benchmark report unavailable</div>
            <div className="state__body">{error}</div>
          </div>
        </div>
      )}

      {!loading && report && (
        <>
          <div className="grid grid--two">
            {systems.map((system) => {
              const item = metrics[system] || {};
              const isReRun = system === "ReRun";
              return (
                <section
                  key={system}
                  className="card"
                  style={isReRun ? { borderColor: "var(--success-border)" } : undefined}
                >
                  <div className="card__header">
                    <div>
                      <h3 className="card__title">{SYSTEM_LABELS[system] || system}</h3>
                      <p className="card__subtitle">
                        {item.total_tasks ?? "—"} benchmark tasks
                      </p>
                    </div>
                    {isReRun && <span className="chip chip--success spacer">proposed</span>}
                  </div>
                  <div className="card__body">
                    <MetricRow label="Task success rate" value={item.task_success_rate} />
                    <MetricRow
                      label="First-attempt success"
                      value={item.first_attempt_success_rate}
                    />
                    <MetricRow label="Average attempts" value={item.avg_attempts} suffix="" />
                    <MetricRow label="False success rate" value={item.false_success_rate} />
                    <MetricRow
                      label="False successes"
                      value={item.false_success_count}
                      suffix=" tasks"
                    />
                  </div>
                </section>
              );
            })}
          </div>

          <div className="card">
            <div className="card__header">
              <div>
                <h3 className="card__title">Per-task results</h3>
                <p className="card__subtitle">
                  {report.task_count ?? "—"} tasks · generated{" "}
                  {report.timestamp ? formatDateTime(new Date(report.timestamp * 1000).toISOString()) : "—"}
                </p>
              </div>
            </div>
            <div className="card__body" style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "var(--text-sm)" }}>
                <thead>
                  <tr style={{ textAlign: "left", color: "var(--text-faint)" }}>
                    <th style={{ padding: "8px 10px", fontWeight: 600 }}>System</th>
                    <th style={{ padding: "8px 10px", fontWeight: 600 }}>Task</th>
                    <th style={{ padding: "8px 10px", fontWeight: 600 }}>Outcome</th>
                    <th style={{ padding: "8px 10px", fontWeight: 600 }}>Attempts</th>
                    <th style={{ padding: "8px 10px", fontWeight: 600 }}>Exit</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(report.detailed_results || {}).flatMap(([system, results]) =>
                    (results || []).map((result) => (
                      <tr key={`${system}-${result.task_id}`} style={{ borderTop: "1px solid var(--border)" }}>
                        <td style={{ padding: "8px 10px" }} className="muted">
                          {system}
                        </td>
                        <td style={{ padding: "8px 10px" }} className="mono">
                          {result.task_id}
                        </td>
                        <td style={{ padding: "8px 10px" }}>
                          <span className={`chip ${result.success ? "chip--success" : "chip--danger"}`}>
                            {result.success ? "success" : "failed"}
                          </span>
                        </td>
                        <td style={{ padding: "8px 10px" }}>{result.attempts}</td>
                        <td style={{ padding: "8px 10px" }} className="mono">
                          {result.exit_code}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            <div className="card__footer">
              Source: {report.source || "evaluation/benchmark_report.json"} · regenerate with{" "}
              <code className="mono">python evaluation/runner.py</code>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
