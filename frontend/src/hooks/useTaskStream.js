import { useCallback, useEffect, useRef, useState } from "react";
import { fetchTask, fetchTaskEvents, taskStreamUrl } from "../services/api";
import { isTerminalState } from "../lib/pipeline";

const MAX_EVENTS = 400;
const REFRESH_THROTTLE_MS = 250;
const POLL_INTERVAL_MS = 2500;
const MAX_BACKOFF_MS = 8000;

/**
 * Keeps one task's detail and event log in sync with the backend.
 *
 * Transport: WebSocket when available, with automatic reconnect (exponential
 * backoff) plus an HTTP polling fallback, so a blocked socket still produces
 * live updates instead of a frozen screen.
 *
 * State is keyed by task id rather than reset in an effect, so switching tasks
 * never renders a stale task under a new id.
 */
export default function useTaskStream(taskId) {
  const [detail, setDetail] = useState(null);
  const [eventState, setEventState] = useState({ taskId: null, items: [] });
  const [streamState, setStreamState] = useState("idle");
  const [errorState, setErrorState] = useState({ taskId: null, message: null });

  const currentId = useRef(taskId);
  const socketRef = useRef(null);
  const connectRef = useRef(null);
  const retryRef = useRef(0);
  const reconnectTimer = useRef(null);
  const pollTimer = useRef(null);
  const refreshTimer = useRef(null);
  const lastRefresh = useRef(0);

  const applyDetail = useCallback((next) => {
    if (next && next.task_id === currentId.current) setDetail(next);
  }, []);

  const refresh = useCallback(async () => {
    const id = currentId.current;
    if (!id) return;
    lastRefresh.current = Date.now();
    try {
      const fresh = await fetchTask(id);
      if (fresh.task_id === currentId.current) setDetail(fresh);
    } catch (err) {
      if (currentId.current === id) setErrorState({ taskId: id, message: err.message });
    }
  }, []);

  /** Coalesces bursts of events into at most one detail refresh per 250 ms. */
  const scheduleRefresh = useCallback(() => {
    if (refreshTimer.current) return;
    const elapsed = Date.now() - lastRefresh.current;
    const delay = Math.max(0, REFRESH_THROTTLE_MS - elapsed);
    refreshTimer.current = setTimeout(() => {
      refreshTimer.current = null;
      refresh();
    }, delay);
  }, [refresh]);

  const stopPolling = useCallback(() => {
    if (pollTimer.current) clearInterval(pollTimer.current);
    pollTimer.current = null;
  }, []);

  const startPolling = useCallback(() => {
    stopPolling();
    pollTimer.current = setInterval(refresh, POLL_INTERVAL_MS);
  }, [refresh, stopPolling]);

  const connect = useCallback(() => {
    const id = currentId.current;
    if (!id) return;

    if (typeof WebSocket === "undefined") {
      setStreamState("polling");
      startPolling();
      return;
    }

    let socket;
    try {
      socket = new WebSocket(taskStreamUrl(id));
    } catch {
      setStreamState("polling");
      startPolling();
      return;
    }

    socketRef.current = socket;
    setStreamState(retryRef.current > 0 ? "reconnecting" : "connecting");

    socket.onopen = () => {
      retryRef.current = 0;
      setStreamState("live");
      stopPolling();
      scheduleRefresh();
    };

    socket.onmessage = (message) => {
      let payload;
      try {
        payload = JSON.parse(message.data);
      } catch {
        return;
      }
      setEventState((previous) => {
        const base = previous.taskId === id ? previous.items : [];
        const items = base.length >= MAX_EVENTS ? base.slice(base.length - MAX_EVENTS + 1) : base;
        return { taskId: id, items: [...items, payload] };
      });
      scheduleRefresh();
    };

    socket.onclose = () => {
      if (currentId.current !== id) return;
      socketRef.current = null;
      retryRef.current += 1;
      // While disconnected, polling keeps the view honest.
      setStreamState("polling");
      startPolling();
      const backoff = Math.min(1000 * 2 ** (retryRef.current - 1), MAX_BACKOFF_MS);
      reconnectTimer.current = setTimeout(() => connectRef.current?.(), backoff);
    };

    socket.onerror = () => {
      try {
        socket.close();
      } catch {
        /* already closing */
      }
    };
  }, [scheduleRefresh, startPolling, stopPolling]);

  useEffect(() => {
    connectRef.current = connect;
  }, [connect]);

  // Load task + persisted events, then attach the live transport.
  useEffect(() => {
    currentId.current = taskId;
    if (!taskId) return undefined;

    const controller = new AbortController();

    (async () => {
      try {
        const [fresh, history] = await Promise.all([
          fetchTask(taskId, controller.signal),
          fetchTaskEvents(taskId, controller.signal).catch(() => []),
        ]);
        if (currentId.current !== taskId) return;
        applyDetail(fresh);
        setEventState({ taskId, items: Array.isArray(history) ? history : [] });
      } catch (err) {
        if (err?.name === "AbortError") return;
        if (currentId.current === taskId) setErrorState({ taskId, message: err.message });
      }
    })();

    retryRef.current = 0;
    connect();

    return () => {
      controller.abort();
      if (socketRef.current) {
        const socket = socketRef.current;
        socketRef.current = null;
        socket.onclose = null;
        try {
          socket.close();
        } catch {
          /* already closed */
        }
      }
      if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
      if (refreshTimer.current) clearTimeout(refreshTimer.current);
      refreshTimer.current = null;
      stopPolling();
    };
  }, [taskId, applyDetail, connect, stopPolling]);

  const task = detail && detail.task_id === taskId ? detail : null;
  const events = eventState.taskId === taskId ? eventState.items : [];
  const error = errorState.taskId === taskId ? errorState.message : null;

  // Stop background timers once the task reaches a terminal state.
  useEffect(() => {
    if (task && isTerminalState(task.state)) {
      stopPolling();
      if (reconnectTimer.current) {
        clearTimeout(reconnectTimer.current);
        reconnectTimer.current = null;
      }
    }
  }, [task, stopPolling]);

  return {
    task,
    events,
    streamState: taskId ? streamState : "idle",
    error,
    loading: Boolean(taskId) && !task && !error,
    refresh,
  };
}
