import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  PIPELINE_STAGES,
  describeState,
  isTerminalState,
  stageStatuses,
  stagesFromEvents,
} from "../lib/pipeline";
import useReducedMotion from "../hooks/useReducedMotion";

const MARKERS = {
  done: "✓",
  active: "●",
  failed: "!",
  pending: "",
  skipped: "–",
};

const STATUS_TEXT = {
  done: "complete",
  active: "running",
  failed: "failed",
  pending: "not started",
  skipped: "skipped",
};

/** Nine real pipeline stages, driven entirely by backend task state. */
export default function StageTimeline({ task, events = [], onCancel, canCancel }) {
  const state = task?.state || "RECEIVED";
  const attempt = task?.current_attempt || 1;
  const maxRetries = task?.max_retries || 3;
  const reducedMotion = useReducedMotion();
  const [announcement, setAnnouncement] = useState("");
  const previousState = useRef(state);

  const reachedStages = useMemo(() => stagesFromEvents(events), [events]);
  const failedStage = useMemo(() => {
    if (!["FAILED", "BLOCKED", "TIMEOUT"].includes(state)) return null;
    const failureEvent = [...events].reverse().find((event) => {
      const type = event?.type || event?.event_type || "";
      return /failed|violation|blocked|execution_finished/.test(type);
    });
    if (!failureEvent) return null;
    const type = failureEvent.type || failureEvent.event_type;
    if (/security|violation|blocked/i.test(type)) return "secure";
    if (/execution|sandbox|timeout/i.test(type)) return "execute";
    return "validate";
  }, [state, events]);

  const stages = useMemo(
    () => stageStatuses(state, { reachedStages, failedStage }),
    [state, reachedStages, failedStage]
  );

  const activeStage = stages.find((stage) => stage.status === "active");
  const meta = describeState(state);
  const terminal = isTerminalState(state);

  // Announce state changes to screen readers without re-announcing on rerenders.
  useEffect(() => {
    if (previousState.current === state) return;
    const current = describeState(state);
    setAnnouncement(
      `Stage changed to ${current.label}${
        activeStage ? ` — ${activeStage.label} stage` : ""
      }. Attempt ${attempt} of ${maxRetries}.`
    );
    previousState.current = state;
  }, [state, activeStage, attempt, maxRetries]);

  return (
    <section className="card" aria-labelledby="pipeline-title">
      <div className="card__header">
        <div>
          <h2 id="pipeline-title" className="card__title">
            Pipeline
          </h2>
          <p className="card__subtitle">
            Understand → Plan → Generate → Secure → Execute → Observe → Diagnose → Repair → Validate
          </p>
        </div>
        <div className="spacer row">
          <span className={`chip chip--${meta.tone === "neutral" ? "" : meta.tone}`}>
            <span className="chip__dot" aria-hidden="true" />
            {meta.label}
          </span>
          <span className="chip" title="Repair loop attempt">
            attempt {attempt} / {maxRetries}
          </span>
          {canCancel && (
            <button type="button" className="btn btn--danger btn--sm" onClick={onCancel}>
              Cancel task
            </button>
          )}
        </div>
      </div>

      <div className="timeline" role="list" aria-label="Pipeline stages">
        {stages.map((stage, index) => {
          const isActive = stage.status === "active";
          return (
            <div
              key={stage.id}
              className="stage"
              data-status={stage.status}
              role="listitem"
              aria-current={isActive ? "step" : undefined}
            >
              <span className="stage__marker" aria-hidden="true">
                {isActive && !reducedMotion ? (
                  <span
                    style={{
                      width: 8,
                      height: 8,
                      borderRadius: "50%",
                      background: "currentColor",
                    }}
                  />
                ) : stage.status === "active" ? (
                  "●"
                ) : (
                  MARKERS[stage.status]
                )}
              </span>
              <span className="stage__label">{stage.label}</span>
              <span className="stage__detail">
                <span className="sr-only">
                  Stage {index + 1} of {PIPELINE_STAGES.length}, {STATUS_TEXT[stage.status]}.{" "}
                </span>
                {stage.status === "pending" ? "" : STATUS_TEXT[stage.status]}
              </span>
            </div>
          );
        })}
      </div>

      <div className="sr-only" role="status" aria-live="polite">
        {announcement || `Task state ${meta.label}.`}
      </div>

      {terminal && task?.state === "COMPLETED" && task?.validation_passed === false && (
        <div className="card__footer" style={{ color: "#e3b341" }}>
          The run exited successfully but failed verification — see the validation panel for the
          reasons.
        </div>
      )}
    </section>
  );
}
