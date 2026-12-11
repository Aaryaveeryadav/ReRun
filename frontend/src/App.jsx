import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import Navbar from "./components/Navbar";
import TaskComposer from "./components/TaskComposer";
import TaskHistory from "./components/TaskHistory";
import StageTimeline from "./components/StageTimeline";
import Inspector from "./components/Inspector";
import ValidationDeliverables from "./components/ValidationDeliverables";
import RunDetails from "./components/RunDetails";
import MemoryIndicator from "./components/MemoryIndicator";
import useTaskStream from "./hooks/useTaskStream";
import { cancelTask, fetchHealth, fetchTasks, submitTask } from "./services/api";
import { isTerminalState } from "./lib/pipeline";

// Secondary views are split out of the initial bundle: the workspace renders
// first, and these load on demand.
const MemoryPanel = lazy(() => import("./components/MemoryPanel"));
const BenchmarkPanel = lazy(() => import("./components/BenchmarkPanel"));
const SettingsPanel = lazy(() => import("./components/SettingsPanel"));

function ViewFallback() {
  return (
    <div className="card card__body stack" aria-busy="true" aria-live="polite">
      <span className="sr-only">Loading view…</span>
      <div className="skeleton" style={{ width: "35%" }} />
      <div className="skeleton" style={{ height: 120 }} />
    </div>
  );
}

const HEALTH_POLL_MS = 30000;
const LIST_REFRESH_MS = 15000;

export default function App() {
  const [view, setView] = useState("workspace");
  const [currentTaskId, setCurrentTaskId] = useState(null);
  const [tasks, setTasks] = useState([]);
  const [stats, setStats] = useState(null);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState(null);
  const [health, setHealth] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState(null);

  const initialized = useRef(false);

  const { task, events, streamState, error: streamError, loading, refresh } =
    useTaskStream(currentTaskId);

  const loadHealth = useCallback(async () => {
    try {
      const data = await fetchHealth();
      setHealth({ ...data, unreachable: false });
    } catch (err) {
      setHealth({
        unreachable: true,
        unreachableReason: err.message,
        llm: { provider: "unknown", ready: false, reason: err.message },
        sandbox: null,
      });
    }
  }, []);

  const loadTasks = useCallback(async () => {
    try {
      const data = await fetchTasks(20);
      setTasks(data.tasks || []);
      setStats(data.stats || null);
      setListError(null);
      return data;
    } catch (err) {
      setListError(err.message);
      return null;
    } finally {
      setListLoading(false);
    }
  }, []);

  // Initial load: health, task list, and the most recent task.
  useEffect(() => {
    loadHealth();
    loadTasks().then((data) => {
      if (initialized.current) return;
      initialized.current = true;
      const first = data?.tasks?.[0];
      if (first) setCurrentTaskId(first.id);
    });
  }, [loadHealth, loadTasks]);

  // Keep provider/sandbox facts fresh; cheap endpoint, low frequency.
  useEffect(() => {
    const timer = setInterval(loadHealth, HEALTH_POLL_MS);
    return () => clearInterval(timer);
  }, [loadHealth]);

  // Refresh the list while a task is running, so the history stays accurate.
  useEffect(() => {
    if (!currentTaskId || !task || isTerminalState(task.state)) return undefined;
    const timer = setInterval(loadTasks, LIST_REFRESH_MS);
    return () => clearInterval(timer);
  }, [currentTaskId, task, loadTasks]);

  // One final refresh when the selected task reaches a terminal state.
  useEffect(() => {
    if (task && isTerminalState(task.state)) loadTasks();
  }, [task, loadTasks]);

  const handleSubmit = async (prompt, maxRetries, networkPolicy, uploadIds) => {
    setIsSubmitting(true);
    setSubmitError(null);
    try {
      const created = await submitTask(prompt, maxRetries, networkPolicy, uploadIds);
      setCurrentTaskId(created.task_id);
      setView("workspace");
      loadTasks();
    } catch (err) {
      setSubmitError(err.message);
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCancel = async () => {
    if (!currentTaskId) return;
    try {
      await cancelTask(currentTaskId);
      refresh();
    } catch (err) {
      setSubmitError(err.message);
    }
  };

  const backendUnreachable = Boolean(health?.unreachable);
  const providerBlocked = !backendUnreachable && health?.llm?.ready === false;
  const disabledReason = backendUnreachable
    ? "The ReRun API is not reachable from this page, so tasks cannot be dispatched."
    : providerBlocked
      ? `Model provider not ready: ${health.llm.reason || "configure credentials for the selected provider."}`
      : null;

  const canCancel = Boolean(task) && !isTerminalState(task.state);

  const workspace = (
    <div className="grid grid--workspace">
      <div className="stack">
        {submitError && (
          <div className="banner banner--danger" role="alert">
            <span className="banner__icon" aria-hidden="true">
              ✕
            </span>
            <div>
              <div className="banner__title">Task submission failed</div>
              {submitError}
            </div>
          </div>
        )}

        <TaskComposer
          onSubmit={handleSubmit}
          isSubmitting={isSubmitting}
          health={health}
          disabledReason={disabledReason}
          onOpenSettings={() => setView("settings")}
        />

        {streamError && (
          <div className="banner banner--danger" role="alert">
            <span className="banner__icon" aria-hidden="true">
              ✕
            </span>
            <div>
              <div className="banner__title">Lost contact with the backend</div>
              {streamError}
            </div>
          </div>
        )}

        {loading && !task && (
          <section className="card card__body stack" aria-busy="true">
            <div className="skeleton" style={{ width: "30%" }} />
            <div className="skeleton" style={{ height: 90 }} />
          </section>
        )}

        {task && (
          <>
            <StageTimeline
              task={task}
              events={events}
              onCancel={handleCancel}
              canCancel={canCancel}
            />
            <MemoryIndicator memory={task.memory} reused={task.reused_from_memory} />
            <ValidationDeliverables taskId={currentTaskId} task={task} />
            <RunDetails uploads={task.uploads || []} executions={task.executions || []} />
          </>
        )}

        {!task && !loading && !currentTaskId && (
          <section className="card">
            <div className="state">
              <div className="state__title">No task selected</div>
              <div className="state__body">
                Describe a task above, optionally attach a data file, and dispatch it. The pipeline
                view, logs, generated code and verified artifacts appear here.
              </div>
            </div>
          </section>
        )}
      </div>

      <div className="stack">
        <TaskHistory
          tasks={tasks}
          currentTaskId={currentTaskId}
          onSelect={setCurrentTaskId}
          loading={listLoading}
          error={listError}
          onRefresh={loadTasks}
        />
        {currentTaskId && (
          <Inspector task={task} events={events} streamState={streamState} health={health} />
        )}
      </div>
    </div>
  );

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>

      <Navbar
        view={view}
        onNavigate={setView}
        health={health}
        stats={stats}
        streamState={currentTaskId ? streamState : "idle"}
      />

      <main id="main" className="container">
        {view === "workspace" && workspace}
        {view !== "workspace" && (
          <Suspense fallback={<ViewFallback />}>
            {view === "memory" && <MemoryPanel />}
            {view === "benchmarks" && <BenchmarkPanel />}
            {view === "settings" && <SettingsPanel onProviderChanged={loadHealth} />}
          </Suspense>
        )}
      </main>

      <footer className="footer">
        <div className="footer__inner">
          <span>
            ReRun · autonomous coding agent · sandboxed execution, verified deliverables
          </span>
          <span>
            {health?.sandbox?.runner === "docker"
              ? "Docker sandbox"
              : health?.sandbox
                ? "Local fallback (no Docker)"
                : "Sandbox status unknown"}
            {health ? ` · ${health.environment}` : ""}
          </span>
        </div>
      </footer>
    </div>
  );
}
