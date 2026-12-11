import React, { useState } from "react";
import LiveLogs from "./LiveLogs";
import CodeViewer from "./CodeViewer";
import TelemetryPanel from "./TelemetryPanel";

const TABS = [
  { id: "trace", label: "Trace" },
  { id: "code", label: "Code" },
  { id: "telemetry", label: "Telemetry" },
];

/** Task inspector: event trace, generated code and sandbox telemetry. */
export default function Inspector({ task, events, streamState, health }) {
  const [tab, setTab] = useState("trace");

  return (
    <section className="card" aria-labelledby="inspector-title">
      <div className="card__header">
        <div>
          <h2 id="inspector-title" className="card__title">
            Inspector
          </h2>
          <p className="card__subtitle">
            {task ? `Task ${task.task_id.slice(0, 8)}` : "No task selected"}
          </p>
        </div>
        <div className="tabs spacer" role="tablist" aria-label="Inspector views">
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              id={`tab-${item.id}`}
              aria-selected={tab === item.id}
              aria-controls="inspector-panel"
              className="tab"
              onClick={() => setTab(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      <div
        className="card__body"
        role="tabpanel"
        id="inspector-panel"
        aria-labelledby={`tab-${tab}`}
        tabIndex={0}
      >
        {tab === "trace" && <LiveLogs events={events} streamState={streamState} />}
        {tab === "code" && (
          <CodeViewer
            codeVersions={task?.code_versions || []}
            latestCode={task?.latest_code}
          />
        )}
        {tab === "telemetry" && <TelemetryPanel health={health} task={task} events={events} />}
      </div>
    </section>
  );
}
