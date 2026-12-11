/**
 * Server-render entry used by `npm run check:render`.
 *
 * Renders the real application, and a second pass with fixture data through the
 * data-driven widgets, to static markup in Node. This catches render-time
 * crashes and verifies that backend state actually drives the UI — without a
 * browser in CI.
 */
import { StrictMode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import App from "./App.jsx";
import StageTimeline from "./components/StageTimeline.jsx";
import ValidationDeliverables from "./components/ValidationDeliverables.jsx";
import LiveLogs from "./components/LiveLogs.jsx";
import RunDetails from "./components/RunDetails.jsx";
import SettingsPanel from "./components/SettingsPanel.jsx";

export function render() {
  return renderToStaticMarkup(
    <StrictMode>
      <App />
    </StrictMode>
  );
}

/**
 * The settings view performs its fetch in an effect, which never runs during a
 * static render — exactly the state a first paint shows. This proves the panel
 * (and its generated .env) renders before any backend answers.
 */
export function renderSettings() {
  return renderToStaticMarkup(
    <StrictMode>
      <SettingsPanel />
    </StrictMode>
  );
}

const RUNNING_TASK = {
  task_id: "11111111-2222-3333-4444-555555555555",
  state: "EXECUTING",
  current_attempt: 2,
  max_retries: 3,
  validation_passed: null,
  artifacts: [],
  uploads: [],
  executions: [],
};

const FINISHED_TASK = {
  task_id: "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
  state: "COMPLETED",
  current_attempt: 1,
  max_retries: 3,
  validation_passed: false,
  validation_score: 0.5,
  validation_failures: ["sales_chart.png was not produced"],
  artifacts: [
    { filename: "summary.csv", file_type: "text/csv", file_size_bytes: 61 },
    { filename: "chart.png", file_type: "image/png", file_size_bytes: 4096 },
  ],
  uploads: [{ upload_id: "u1", filename: "sales.csv", size_bytes: 85 }],
  executions: [
    { attempt: 1, exit_code: 0, duration_ms: 830, oom_killed: false, timeout: false, stderr_excerpt: null },
  ],
};

const EVENTS = [
  { type: "task_created", agent: "master_agent", timestamp: "2026-01-01T10:00:00Z", details: { prompt: "demo" } },
  { type: "security_check_passed", agent: "security_engine", timestamp: "2026-01-01T10:00:01Z", details: {} },
  { type: "validation_result", agent: "task_validator", timestamp: "2026-01-01T10:00:02Z", details: { failures: ["sales_chart.png was not produced"] } },
];

export function renderFixtures() {
  return renderToStaticMarkup(
    <StrictMode>
      <div>
        <StageTimeline task={RUNNING_TASK} events={[]} canCancel onCancel={() => {}} />
        <ValidationDeliverables taskId={FINISHED_TASK.task_id} task={FINISHED_TASK} />
        <RunDetails uploads={FINISHED_TASK.uploads} executions={FINISHED_TASK.executions} />
        <LiveLogs events={EVENTS} streamState="live" />
      </div>
    </StrictMode>
  );
}
