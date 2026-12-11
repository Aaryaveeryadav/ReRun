import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  fetchProviderSettings,
  resetProviderSettings,
  saveProviderSettings,
  testProviderCredentials,
} from "../services/api";
import { buildEnvFile, downloadTextFile } from "../lib/providerSetup";

const TOKEN_STORAGE_KEY = "rerun.adminToken";

function readStoredToken() {
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

function storeToken(value) {
  try {
    if (value) window.sessionStorage.setItem(TOKEN_STORAGE_KEY, value);
    else window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    /* storage can be blocked; the field keeps working for this render */
  }
}

const SOURCE_LABEL = {
  env: "backend environment (.env)",
  runtime: "applied in this session",
};

export default function SettingsPanel({ onProviderChanged }) {
  const [state, setState] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);

  const [provider, setProvider] = useState("openai");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [adminToken, setAdminToken] = useState(() => readStoredToken());
  const [showKey, setShowKey] = useState(false);
  const [busy, setBusy] = useState(null);
  const [result, setResult] = useState(null);
  const [exportNote, setExportNote] = useState(null);

  const applySettings = useCallback((data) => {
    setState(data);
    const initial =
      data.runtime_override?.provider || data.env?.provider || data.providers?.[0]?.id || "openai";
    setProvider((current) => (data.providers?.some((p) => p.id === current) ? current : initial));
    setModel((current) => current || data.runtime_override?.model || "");
  }, []);

  // Refresh button (and post-change reload): explicit user action, so the
  // loading flag can flip synchronously.
  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      applySettings(await fetchProviderSettings());
    } catch (err) {
      setLoadError({ message: err.message, kind: err.kind || "http" });
      setState(null);
    } finally {
      setLoading(false);
    }
  }, [applySettings]);

  // First load. State is only touched after the await, so the initial paint
  // renders the skeleton without a cascading re-render.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await fetchProviderSettings();
        if (!cancelled) applySettings(data);
      } catch (err) {
        if (!cancelled) setLoadError({ message: err.message, kind: err.kind || "http" });
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [applySettings]);

  const catalog = state?.providers || [];
  const selected = catalog.find((entry) => entry.id === provider) || null;
  const needsKey = selected?.needs_key ?? true;

  const payload = useMemo(
    () => ({ provider, apiKey, model, baseUrl }),
    [provider, apiKey, model, baseUrl]
  );

  const envFile = useMemo(
    () => buildEnvFile({ provider, apiKey, model, baseUrl, adminToken }),
    [provider, apiKey, model, baseUrl, adminToken]
  );

  const active = state?.active;
  const unreachable = loadError && (loadError.kind === "no-api" || loadError.kind === "network");

  const onChooseProvider = (nextId) => {
    setProvider(nextId);
    setApiKey("");
    setModel("");
    setBaseUrl("");
    setResult(null);
  };

  const runTest = async () => {
    setBusy("test");
    setResult(null);
    storeToken(adminToken);
    try {
      const outcome = await testProviderCredentials(payload, adminToken);
      setResult(
        outcome.ok
          ? {
              tone: "success",
              title: "Credentials work",
              detail: `${outcome.model || provider} answered in ${Math.round(
                outcome.latency_ms || 0
              )} ms${outcome.reply ? ` · reply: “${outcome.reply}”` : ""}.`,
            }
          : { tone: "danger", title: "The provider rejected this configuration", detail: outcome.error }
      );
    } catch (err) {
      setResult({ tone: "danger", title: "Could not run the test", detail: err.message });
    } finally {
      setBusy(null);
    }
  };

  const onApply = async (event) => {
    event.preventDefault();
    if (needsKey && !apiKey.trim()) {
      setResult({
        tone: "danger",
        title: "API key required",
        detail: `${selected?.label || provider} needs a key before it can be applied.`,
      });
      return;
    }
    setBusy("save");
    setResult(null);
    storeToken(adminToken);
    try {
      await saveProviderSettings(payload, adminToken);
      setResult({
        tone: "success",
        title: "Applied to this backend",
        detail:
          "New tasks use this provider immediately. It is held in backend memory only, so it disappears on restart — download the .env file below to make it permanent.",
      });
      await load();
      onProviderChanged?.();
    } catch (err) {
      setResult({ tone: "danger", title: "Could not apply the configuration", detail: err.message });
    } finally {
      setBusy(null);
    }
  };

  const onReset = async () => {
    setBusy("reset");
    setResult(null);
    try {
      await resetProviderSettings(adminToken);
      setResult({
        tone: "success",
        title: "Reverted to the backend environment",
        detail: "The key applied here has been discarded; the .env / environment settings are active again.",
      });
      await load();
      onProviderChanged?.();
    } catch (err) {
      setResult({ tone: "danger", title: "Could not revert", detail: err.message });
    } finally {
      setBusy(null);
    }
  };

  const onDownload = () => {
    const ok = downloadTextFile(".env", envFile);
    setExportNote(
      ok
        ? "Downloaded. Move the file to the repository root (next to run.py). If your browser renamed it to “env”, rename it back to “.env”."
        : "This browser blocked the download. Copy the contents instead."
    );
  };

  const onCopy = async () => {
    try {
      await navigator.clipboard.writeText(envFile);
      setExportNote("Copied. Paste it into a file named .env at the repository root.");
    } catch {
      setExportNote("Clipboard access was blocked — select the text below and copy it manually.");
    }
  };

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h2>Model provider</h2>
          <p>
            ReRun generates and validates code with an LLM. Choose the provider here, or export a{" "}
            <code className="mono">.env</code> file if this deployment has no backend attached.
          </p>
        </div>
        <button type="button" className="btn btn--ghost" onClick={load} disabled={loading}>
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {loadError && (
        <div
          className={`banner banner--${unreachable ? "warning" : "danger"}`}
          role={unreachable ? "status" : "alert"}
        >
          <span className="banner__icon" aria-hidden="true">
            {unreachable ? "!" : "✕"}
          </span>
          <div>
            <div className="banner__title">
              {unreachable ? "No backend attached to this page" : "Could not load provider settings"}
            </div>
            {loadError.message}
            {unreachable && (
              <p className="hint" style={{ marginTop: 6 }}>
                A static host such as Vercel can serve this dashboard but cannot hold a provider
                key. Use the .env export below on the machine that runs the backend.
              </p>
            )}
          </div>
        </div>
      )}

      {loading && !state && !loadError && (
        <section className="card card__body stack" aria-busy="true">
          <div className="skeleton" style={{ width: "30%" }} />
          <div className="skeleton" style={{ height: 88 }} />
        </section>
      )}

      {state && (
        <section className="card">
          <div className="card__header">
            <div>
              <h3 className="card__title">Active provider</h3>
              <p className="card__subtitle">Reported by the backend at this moment</p>
            </div>
            <span className={`chip chip--${active?.ready ? "success" : "danger"}`}>
              <span className="chip__dot" aria-hidden="true" />
              {active?.ready ? "ready" : "not ready"}
            </span>
          </div>
          <div className="card__body">
            <div className="kv">
              <div className="kv__item">
                <div className="kv__label">Provider</div>
                <div className="kv__value">{active?.provider || "unknown"}</div>
              </div>
              <div className="kv__item">
                <div className="kv__label">Source</div>
                <div className="kv__value">{SOURCE_LABEL[active?.source] || active?.source || "—"}</div>
              </div>
              <div className="kv__item">
                <div className="kv__label">API key</div>
                <div className="kv__value">{active?.key_present ? "present" : "not set"}</div>
              </div>
              <div className="kv__item">
                <div className="kv__label">Model</div>
                <div className="kv__value">
                  {state.runtime_override?.model || state.env?.model || "provider default"}
                </div>
              </div>
            </div>
            {active?.reason && (
              <p className="hint" style={{ marginTop: "var(--s-3)" }}>
                {active.reason}
              </p>
            )}
          </div>
        </section>
      )}

      {state && !state.editable && (
        <div className="banner banner--warning" role="status">
          <span className="banner__icon" aria-hidden="true">
            !
          </span>
          <div>
            <div className="banner__title">Keys can only come from the environment here</div>
            {state.editable_reason}
          </div>
        </div>
      )}

      {state?.editable && (
        <form className="card" onSubmit={onApply}>
          <div className="card__header">
            <div>
              <h3 className="card__title">Use your own key</h3>
              <p className="card__subtitle">
                Sent once to your backend, kept in its memory, never returned to this page.
              </p>
            </div>
          </div>

          <div className="card__body stack">
            <fieldset className="fieldset" disabled={Boolean(busy)}>
              <legend className="sr-only">Provider credentials</legend>

              <div className="field-row">
                <div className="field">
                  <label className="label" htmlFor="provider-select">
                    Provider
                  </label>
                  <select
                    id="provider-select"
                    className="select"
                    value={provider}
                    onChange={(event) => onChooseProvider(event.target.value)}
                  >
                    {catalog.length === 0 && <option value={provider}>{provider}</option>}
                    {catalog.map((entry) => (
                      <option key={entry.id} value={entry.id}>
                        {entry.label}
                      </option>
                    ))}
                  </select>
                  {selected?.keys_url && (
                    <p className="hint">
                      Get a key from{" "}
                      <a href={selected.keys_url} target="_blank" rel="noreferrer noopener">
                        {selected.label}
                      </a>
                      .
                    </p>
                  )}
                </div>

                {needsKey && (
                  <div className="field">
                    <label className="label" htmlFor="api-key">
                      API key
                    </label>
                    <input
                      id="api-key"
                      className="input mono"
                      type={showKey ? "text" : "password"}
                      value={apiKey}
                      onChange={(event) => setApiKey(event.target.value)}
                      placeholder={provider === "openai" ? "sk-…" : "AIza…"}
                      autoComplete="off"
                      spellCheck={false}
                      aria-describedby="api-key-hint"
                    />
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={showKey}
                        onChange={(event) => setShowKey(event.target.checked)}
                      />
                      Show key
                    </label>
                    <p className="hint" id="api-key-hint">
                      The full key is never displayed again by the backend.
                    </p>
                  </div>
                )}

                <div className="field">
                  <label className="label" htmlFor="model-input">
                    Model
                  </label>
                  <input
                    id="model-input"
                    className="input mono"
                    type="text"
                    value={model}
                    onChange={(event) => setModel(event.target.value)}
                    placeholder={selected?.default_model || "provider default"}
                    autoComplete="off"
                    spellCheck={false}
                  />
                  <p className="hint">Leave blank to use the provider default.</p>
                </div>
              </div>

              <details className="details">
                <summary>Advanced: custom endpoint</summary>
                <div className="field" style={{ marginTop: "var(--s-3)" }}>
                  <label className="label" htmlFor="base-url">
                    Base URL
                  </label>
                  <input
                    id="base-url"
                    className="input mono"
                    type="url"
                    value={baseUrl}
                    onChange={(event) => setBaseUrl(event.target.value)}
                    placeholder={selected?.default_base_url || "https://…"}
                    autoComplete="off"
                    spellCheck={false}
                    aria-describedby="base-url-hint"
                  />
                  <p className="hint" id="base-url-hint">
                    For Azure OpenAI, a proxy, or any OpenAI-compatible server. Remote endpoints
                    must use https.
                  </p>
                </div>
              </details>

              <div className="field" style={{ maxWidth: 420 }}>
                <label className="label" htmlFor="admin-token">
                  Admin token
                </label>
                <input
                  id="admin-token"
                  className="input mono"
                  type="password"
                  value={adminToken}
                  onChange={(event) => setAdminToken(event.target.value)}
                  placeholder="RERUN_ADMIN_TOKEN from the backend"
                  autoComplete="off"
                  spellCheck={false}
                  aria-describedby="admin-token-hint"
                />
                <p className="hint" id="admin-token-hint">
                  Required to change credentials. Kept in this browser tab only, never in local
                  storage.
                </p>
              </div>
            </fieldset>

            {result && (
              <div className={`banner banner--${result.tone}`} role="status">
                <span className="banner__icon" aria-hidden="true">
                  {result.tone === "success" ? "✓" : "✕"}
                </span>
                <div>
                  <div className="banner__title">{result.title}</div>
                  {result.detail}
                </div>
              </div>
            )}
          </div>

          <div className="card__footer">
            <div className="row">
              <button
                type="button"
                className="btn btn--ghost"
                onClick={runTest}
                disabled={Boolean(busy) || !adminToken || (needsKey && !apiKey)}
              >
                {busy === "test" ? "Testing…" : "Test credentials"}
              </button>
              <button type="submit" className="btn btn--primary" disabled={Boolean(busy)}>
                {busy === "save" ? "Applying…" : "Apply to this backend"}
              </button>
              {state.runtime_override && (
                <button
                  type="button"
                  className="btn btn--danger btn--sm"
                  onClick={onReset}
                  disabled={Boolean(busy)}
                >
                  {busy === "reset" ? "Reverting…" : "Revert to environment"}
                </button>
              )}
            </div>
          </div>
        </form>
      )}

      <section className="card">
        <div className="card__header">
          <div>
            <h3 className="card__title">Make it permanent with a .env file</h3>
            <p className="card__subtitle">
              Built in your browser from the fields above — nothing is uploaded by this button.
            </p>
          </div>
        </div>
        <div className="card__body stack">
          <p className="muted" style={{ margin: 0 }}>
            The repository does not ship a <code className="mono">.env</code> file, and dotfiles are
            hidden by default in most file managers. Save this next to{" "}
            <code className="mono">run.py</code>, then restart the backend.
          </p>
          <pre className="code code--wrap" aria-label="Generated .env contents">
            {envFile}
          </pre>
          <div className="row">
            <button type="button" className="btn btn--primary btn--sm" onClick={onDownload}>
              Download .env
            </button>
            <button type="button" className="btn btn--ghost btn--sm" onClick={onCopy}>
              Copy to clipboard
            </button>
          </div>
          {exportNote && (
            <p className="hint" role="status">
              {exportNote}
            </p>
          )}
        </div>
      </section>

      <section className="card">
        <div className="card__header">
          <div>
            <h3 className="card__title">How keys are handled</h3>
          </div>
        </div>
        <div className="card__body">
          <ul className="list">
            <li className="list-item">
              <div className="list-item__main">
                <div className="list-item__title">Server-side only</div>
                <div className="list-item__meta">
                  The browser never calls the model vendor directly, so a key is useless in the page
                  source or a public build.
                </div>
              </div>
            </li>
            <li className="list-item">
              <div className="list-item__main">
                <div className="list-item__title">Memory, not database</div>
                <div className="list-item__meta">
                  A key applied here lives in backend process memory. It is dropped on restart and
                  is never written to SQLite or the logs.
                </div>
              </div>
            </li>
            <li className="list-item">
              <div className="list-item__main">
                <div className="list-item__title">Admin-gated</div>
                <div className="list-item__meta">
                  Changing credentials requires <code className="mono">RERUN_ADMIN_TOKEN</code> to be
                  set on the backend and sent with the request. Without it the endpoint stays off.
                </div>
              </div>
            </li>
            <li className="list-item">
              <div className="list-item__main">
                <div className="list-item__title">Verified before it is trusted</div>
                <div className="list-item__meta">
                  “Test credentials” performs one real, minimal model call, so a wrong key or a
                  blocked network shows up here instead of mid-task.
                </div>
              </div>
            </li>
          </ul>
        </div>
      </section>
    </div>
  );
}
