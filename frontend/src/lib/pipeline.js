/** Formatting + pipeline helpers shared by the workspace UI. */

const BYTE_UNITS = ["B", "KB", "MB", "GB"];

export function formatBytes(bytes) {
  if (bytes === null || bytes === undefined) return "—";
  if (bytes < 1024) return `${bytes} B`;
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit === 1 ? 1 : 2)} ${BYTE_UNITS[unit]}`;
}

export function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  const mins = Math.floor(seconds / 60);
  return `${mins}m ${Math.round(seconds % 60)}s`;
}

export function formatClock(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString([], {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatDateTime(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function relativeTime(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

/**
 * The nine stages shown in the UI, mapped onto the backend's 17-state FSM.
 * `states` are the states in which the stage is the one currently running.
 */
export const PIPELINE_STAGES = [
  { id: "understand", label: "Understand", states: ["RECEIVED"] },
  { id: "plan", label: "Plan", states: ["PLANNING", "PLAN_READY", "REPLANNING"] },
  { id: "generate", label: "Generate", states: ["GENERATING", "RETRYING"] },
  { id: "secure", label: "Secure", states: ["SECURITY_CHECK"] },
  { id: "execute", label: "Execute", states: ["EXECUTING"] },
  { id: "observe", label: "Observe", states: ["OBSERVING"] },
  { id: "diagnose", label: "Diagnose", states: ["ANALYZING_FAILURE"] },
  { id: "repair", label: "Repair", states: ["REPAIRING"] },
  { id: "validate", label: "Validate", states: ["VALIDATING"] },
];

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "BLOCKED", "CANCELLED", "TIMEOUT"]);

export const isTerminalState = (state) => TERMINAL_STATES.has(state);

/** Human label + tone for a task state. */
export function describeState(state) {
  switch (state) {
    case "RECEIVED":
      return { label: "Received", tone: "info" };
    case "PLANNING":
      return { label: "Planning", tone: "info" };
    case "PLAN_READY":
      return { label: "Plan ready", tone: "info" };
    case "GENERATING":
      return { label: "Generating code", tone: "info" };
    case "SECURITY_CHECK":
      return { label: "Security check", tone: "info" };
    case "EXECUTING":
      return { label: "Executing in sandbox", tone: "accent" };
    case "OBSERVING":
      return { label: "Observing", tone: "info" };
    case "ANALYZING_FAILURE":
      return { label: "Diagnosing failure", tone: "warning" };
    case "REPAIRING":
      return { label: "Repairing", tone: "warning" };
    case "RETRYING":
      return { label: "Retrying", tone: "warning" };
    case "VALIDATING":
      return { label: "Validating", tone: "info" };
    case "REPLANNING":
      return { label: "Replanning", tone: "warning" };
    case "COMPLETED":
      return { label: "Completed", tone: "success" };
    case "FAILED":
      return { label: "Failed", tone: "danger" };
    case "BLOCKED":
      return { label: "Blocked by policy", tone: "danger" };
    case "TIMEOUT":
      return { label: "Timed out", tone: "warning" };
    case "CANCELLED":
      return { label: "Cancelled", tone: "neutral" };
    default:
      return { label: state || "Unknown", tone: "neutral" };
  }
}

/**
 * Resolve per-stage status from the real task state.
 *
 * `reachedStages` (optional) lists stages observed in the event stream, which
 * lets a finished task keep "Diagnose"/"Repair" marked done after the state
 * machine has moved on to Validate.
 */
export function stageStatuses(state, { reachedStages = [], failedStage = null } = {}) {
  const activeIndex = PIPELINE_STAGES.findIndex((stage) => stage.states.includes(state));
  const terminal = isTerminalState(state);
  const reached = new Set(reachedStages);
  const failedSet = failedStage ? new Set([failedStage]) : new Set();

  return PIPELINE_STAGES.map((stage, index) => {
    const isActive = !terminal && index === activeIndex;
    const wasReached = reached.has(stage.id) || (activeIndex >= 0 && index < activeIndex);

    let status = "pending";
    if (isActive) status = "active";
    else if (failedSet.has(stage.id)) status = "failed";
    else if (wasReached) status = "done";
    else if (terminal && state === "COMPLETED") status = "done";

    // A task that ends before reaching later stages leaves them pending, which
    // reads honestly as "not run" rather than "passed".
    return { ...stage, status };
  });
}

/** Stages implied by a persisted event stream (used after a page reload). */
export function stagesFromEvents(events = []) {
  const reached = [];
  const push = (id) => {
    if (id && !reached.includes(id)) reached.push(id);
  };

  for (const event of events) {
    const type = event?.type || event?.event_type || "";
    if (type === "plan_generated") push("plan");
    if (type === "code_generated") push("generate");
    if (type === "security_check_passed" || type === "security_violation") push("secure");
    if (type === "execution_finished" || type === "timeout_detected" || type === "sandbox_started")
      push("execute");
    if (type === "failure_analyzed") push("observe");
    if (type === "recovery_started") push("diagnose");
    if (type === "repair_produced") push("repair");
    if (type === "validation_result") push("validate");
    if (type === "inputs_staged" || type === "task_created") push("understand");
  }
  return reached;
}

const EVENT_TONES = [
  [/failed|violation|blocked|error/i, "danger"],
  [/completed|passed|succeeded|stored/i, "success"],
  [/recovery|repair|retry|timeout|warning/i, "warning"],
  [/memory|validation|code|plan/i, "info"],
];

export function eventTone(type = "") {
  for (const [pattern, tone] of EVENT_TONES) {
    if (pattern.test(type)) return tone;
  }
  return "neutral";
}

const DETAIL_PRIORITY = [
  "message",
  "reason",
  "error_message",
  "summary",
  "explanation",
  "output",
  "failures",
];

/** Turn an event's details object into one readable line. */
export function describeEventDetails(details) {
  if (!details || typeof details !== "object") return "";
  for (const key of DETAIL_PRIORITY) {
    const value = details[key];
    if (value === null || value === undefined || value === "") continue;
    if (Array.isArray(value)) {
      if (!value.length) continue;
      return value.map((item) => (typeof item === "string" ? item : JSON.stringify(item))).join("; ");
    }
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  }
  const entries = Object.entries(details);
  if (!entries.length) return "";
  return entries
    .slice(0, 4)
    .map(([key, value]) => {
      const rendered =
        value && typeof value === "object" ? JSON.stringify(value) : String(value);
      return `${key}: ${rendered}`;
    })
    .join(" · ");
}

/** One-line description of an upload's profile, for the composer and task view. */
export function profileSummary(profile) {
  if (!profile) return "";
  if (Array.isArray(profile.columns) && profile.columns.length) {
    const names = profile.columns.slice(0, 4).map((column) => column.name).join(", ");
    const rows = profile.row_count != null ? `${profile.row_count} rows · ` : "";
    return `${rows}${names}${profile.columns.length > 4 ? ", …" : ""}`;
  }
  if (profile.structure && Array.isArray(profile.structure.keys)) {
    return `${profile.structure.root_type} · ${profile.structure.keys.slice(0, 4).join(", ")}`;
  }
  if (profile.excerpt) {
    const words = profile.excerpt.trim().split(/\s+/).filter(Boolean).length;
    return `${words} words`;
  }
  return profile.kind || "";
}
