import React from "react";

const VIEWS = [
  { id: "workspace", label: "Workspace" },
  { id: "memory", label: "Task memory" },
  { id: "benchmarks", label: "Benchmarks" },
  { id: "settings", label: "Settings" },
];

function ProviderChip({ health }) {
  if (!health) {
    return (
      <span className="chip" title="Checking backend health">
        <span className="chip__dot" aria-hidden="true" />
        checking…
      </span>
    );
  }
  const llm = health.llm || {};
  const isMock = llm.provider === "mock";
  const ready = llm.ready !== false;
  const tone = !ready ? "danger" : isMock ? "warning" : "success";
  const label = !ready ? "model offline" : isMock ? "mock model" : `${llm.provider} model`;
  return (
    <span
      className={`chip chip--${tone}`}
      title={
        !ready
          ? llm.reason || "The configured model provider is not ready."
          : isMock
            ? "No API key configured: the deterministic mock provider generates template code. Set LLM_PROVIDER + your key in .env for real generation."
            : `Provider: ${llm.provider}`
      }
    >
      <span className="chip__dot" aria-hidden="true" />
      {label}
    </span>
  );
}

function StreamChip({ streamState }) {
  const map = {
    live: { tone: "success", label: "live stream" },
    connecting: { tone: "info", label: "connecting…" },
    reconnecting: { tone: "info", label: "reconnecting…" },
    polling: { tone: "warning", label: "polling" },
    idle: { tone: "neutral", label: "idle" },
  };
  const { tone, label } = map[streamState] || map.idle;
  return (
    <span className={`chip chip--${tone}`} title="Backend update channel for the selected task">
      <span className="chip__dot" aria-hidden="true" />
      {label}
    </span>
  );
}

export default function Navbar({ view, onNavigate, health, stats, streamState }) {
  return (
    <header className="topbar">
      <div className="topbar__inner">
        <div className="brand">
          <div className="brand__mark" aria-hidden="true">
            R
          </div>
          <div className="brand__text">
            <div className="brand__name">ReRun</div>
            <div className="brand__tagline">Autonomous coding agent with sandboxed verification</div>
          </div>
        </div>

        <nav className="nav" aria-label="Primary">
          {VIEWS.map((item) => (
            <button
              key={item.id}
              type="button"
              className="nav__link"
              aria-current={view === item.id ? "page" : undefined}
              onClick={() => onNavigate(item.id)}
            >
              {item.label}
            </button>
          ))}
        </nav>

        <div className="topbar__meta">
          {stats && stats.total_tasks > 0 && (
            <span
              className="chip"
              title={`${stats.completed_tasks} of ${stats.total_tasks} tasks completed`}
            >
              {Math.round((stats.success_rate || 0) * 100)}% success
            </span>
          )}
          <ProviderChip health={health} />
          <StreamChip streamState={streamState} />
        </div>
      </div>
    </header>
  );
}
