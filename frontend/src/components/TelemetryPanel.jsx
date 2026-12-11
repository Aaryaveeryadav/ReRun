import React from "react";
import { formatDuration } from "../lib/pipeline";

function Stat({ label, value, hint }) {
  return (
    <div className="kv__item">
      <div className="kv__label">{label}</div>
      <div className="kv__value" title={typeof value === "string" ? value : undefined}>
        {value}
      </div>
      {hint && <div className="list-item__meta">{hint}</div>}
    </div>
  );
}

/** Sandbox facts and per-attempt resource usage. Nothing here is estimated. */
export default function TelemetryPanel({ health, task, events = [] }) {
  const sandbox = health?.sandbox;
  const runs = task?.executions || [];
  const lastRun = runs.length ? runs[runs.length - 1] : null;
  const limits = sandbox?.limits || {};

  const securityOutcome = [...events]
    .reverse()
    .find((event) => {
      const type = event?.type || event?.event_type || "";
      return type === "security_check_passed" || type === "security_violation";
    });
  const securityPassed = securityOutcome
    ? (securityOutcome.type || securityOutcome.event_type) === "security_check_passed"
    : null;

  const runnerLabel = !sandbox
    ? "checking…"
    : sandbox.runner === "docker"
      ? "Docker container"
      : sandbox.runner === "local_isolated_fallback"
        ? "Local fallback (dev)"
        : "Unavailable";

  const memLimit = limits.max_memory_mb;
  const memUsed = lastRun?.memory_usage_mb;

  return (
    <div className="stack">
      {sandbox && sandbox.runner !== "docker" && (
        <div className="banner banner--warning" role="note">
          <span className="banner__icon" aria-hidden="true">
            ⚠
          </span>
          <div>
            <div className="banner__title">Docker sandbox not active</div>
            {sandbox.docker_error || "The sandbox image is not available on this host."} Runs use
            the local fallback: rlimits and a disposable directory, but no network namespace
            isolation.
          </div>
        </div>
      )}

      <div className="kv">
        <Stat label="Sandbox runner" value={runnerLabel} />
        <Stat
          label="Network isolation"
          value={sandbox ? (sandbox.network_isolation ? "enforced" : "not enforced") : "—"}
        />
        <Stat
          label="Time limit"
          value={limits.max_execution_time_sec ? `${limits.max_execution_time_sec}s` : "—"}
        />
        <Stat
          label="Security policy"
          value={securityPassed === null ? "not run yet" : securityPassed ? "AST check passed" : "violation found"}
        />
      </div>

      <div>
        <span className="label">Last execution</span>
        {lastRun ? (
          <div className="stack" style={{ marginTop: "var(--s-2)", gap: "var(--s-3)" }}>
            <div className="kv">
              <Stat label="Exit code" value={lastRun.exit_code} />
              <Stat label="Duration" value={formatDuration((lastRun.duration_ms || 0) / 1000)} />
              <Stat
                label="Peak memory"
                value={memUsed ? `${memUsed.toFixed(0)} MB` : "not reported"}
                hint={memLimit ? `limit ${memLimit} MB` : undefined}
              />
              <Stat
                label="CPU"
                value={lastRun.cpu_usage_pct ? `${(lastRun.cpu_usage_pct * 100).toFixed(0)}%` : "not reported"}
              />
            </div>
            {memUsed && memLimit ? (
              <div>
                <div className="row row--between">
                  <span className="hint">Memory against limit</span>
                  <span className="hint mono">
                    {memUsed.toFixed(0)} / {memLimit} MB
                  </span>
                </div>
                <div className="meter">
                  <div
                    className="meter__fill"
                    style={{
                      width: `${Math.min(100, (memUsed / memLimit) * 100)}%`,
                      background: memUsed / memLimit > 0.8 ? "var(--warning)" : "var(--info)",
                    }}
                  />
                </div>
              </div>
            ) : null}
          </div>
        ) : (
          <p className="hint" style={{ marginTop: "var(--s-2)" }}>
            No sandbox run recorded yet.
          </p>
        )}
      </div>

      <div className="card__footer" style={{ borderRadius: 0, border: "none", padding: 0, background: "none" }}>
        Environment: {health?.environment || "unknown"} · uploads mounted read-only · generated code
        runs with a fixed time limit and no host filesystem access.
      </div>
    </div>
  );
}
