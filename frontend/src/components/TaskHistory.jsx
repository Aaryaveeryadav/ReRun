import React from "react";
import { describeState, relativeTime } from "../lib/pipeline";

/** Recent tasks from GET /api/tasks. Selecting one loads it into the workspace. */
export default function TaskHistory({ tasks = [], currentTaskId, onSelect, loading, error, onRefresh }) {
  return (
    <section className="card" aria-labelledby="history-title">
      <div className="card__header">
        <div>
          <h2 id="history-title" className="card__title">
            Recent tasks
          </h2>
          <p className="card__subtitle">{tasks.length} most recent</p>
        </div>
        <button type="button" className="btn btn--ghost btn--sm spacer" onClick={onRefresh}>
          Refresh
        </button>
      </div>

      <div className="card__body card__body--tight">
        {error && (
          <div className="banner banner--danger" role="alert">
            <span className="banner__icon" aria-hidden="true">
              ✕
            </span>
            <div>{error}</div>
          </div>
        )}

        {loading && !tasks.length && (
          <div className="stack" aria-busy="true">
            {[0, 1, 2].map((row) => (
              <div key={row} className="skeleton" style={{ height: 52 }} />
            ))}
          </div>
        )}

        {!loading && !error && tasks.length === 0 && (
          <div className="state">
            <div className="state__title">No tasks yet</div>
            <div className="state__body">
              Dispatch a task above; its pipeline, logs and artifacts appear here.
            </div>
          </div>
        )}

        <div className="list">
          {tasks.map((task) => {
            const meta = describeState(task.state);
            const selected = task.id === currentTaskId;
            return (
              <button
                key={task.id}
                type="button"
                className="task-item"
                aria-current={selected ? "true" : undefined}
                onClick={() => onSelect(task.id)}
              >
                <div className="list-item__main">
                  <div className="task-item__prompt">{task.prompt}</div>
                  <div className="task-item__meta">
                    {meta.label} · {relativeTime(task.created_at)} · attempt {task.current_attempt}/
                    {task.max_retries}
                  </div>
                </div>
                <span
                  className={`chip ${meta.tone === "neutral" ? "" : `chip--${meta.tone}`}`}
                  aria-hidden="true"
                >
                  <span className="chip__dot" />
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
}
