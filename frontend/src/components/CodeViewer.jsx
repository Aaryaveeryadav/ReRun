import React, { useMemo, useState } from "react";

function CodeLines({ code }) {
  const lines = useMemo(() => (code || "").split("\n"), [code]);
  return (
    <pre className="code">
      {lines.map((line, index) => (
        <div key={index} className="code__line">
          <span className="code__lineno" aria-hidden="true">
            {index + 1}
          </span>
          <span>{line || " "}</span>
        </div>
      ))}
    </pre>
  );
}

function DiffLines({ diff }) {
  const lines = useMemo(() => (diff || "").split("\n"), [diff]);
  return (
    <pre className="diff">
      {lines.map((line, index) => {
        let className = "";
        if (line.startsWith("+") && !line.startsWith("+++")) className = "diff__line--add";
        else if (line.startsWith("-") && !line.startsWith("---")) className = "diff__line--del";
        return (
          <div key={index} className={className}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

export default function CodeViewer({ codeVersions = [], latestCode }) {
  // `null` means "follow the newest version", so a newly generated version is
  // picked up without a state-syncing effect.
  const [selected, setSelected] = useState(null);
  const [mode, setMode] = useState("code");
  const [copied, setCopied] = useState(false);

  const latestIndex = codeVersions.length - 1;
  const activeIndex = selected === null ? latestIndex : Math.min(selected, latestIndex);
  const version = activeIndex >= 0 ? codeVersions[activeIndex] : null;
  const isLatest = activeIndex === latestIndex;
  const supportsCode = Boolean(version?.source_code);

  // The detail API returns source only for the latest version; older entries
  // carry metadata and a diff. Say so instead of showing the wrong code.
  const code = supportsCode ? version.source_code : latestCode || "";
  const staleNotice = !isLatest && !supportsCode && latestCode;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  const download = () => {
    if (!code) return;
    const blob = new Blob([code], { type: "text/x-python" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = version?.entrypoint || "main.py";
    anchor.click();
    URL.revokeObjectURL(url);
  };

  if (!codeVersions.length && !latestCode) {
    return (
      <div className="state">
        <div className="state__title">No code yet</div>
        <div className="state__body">
          Generated code appears here once the coding agent produces its first version.
        </div>
      </div>
    );
  }

  return (
    <div>
      <div className="row" style={{ marginBottom: "var(--s-3)" }}>
        <div className="row" role="tablist" aria-label="Code versions">
          {codeVersions.map((item, index) => (
            <button
              key={`${item.version}-${index}`}
              type="button"
              role="tab"
              aria-selected={activeIndex === index}
              className="tab"
              onClick={() => setSelected(index)}
              style={{ flex: "0 0 auto" }}
            >
              {item.version_tag || `v${item.version}`}
            </button>
          ))}
        </div>
        <span className="spacer" />
        <div className="tabs" style={{ padding: 2 }}>
          <button
            type="button"
            className="tab"
            aria-selected={mode === "code"}
            onClick={() => setMode("code")}
          >
            Code
          </button>
          <button
            type="button"
            className="tab"
            aria-selected={mode === "diff"}
            onClick={() => setMode("diff")}
            disabled={!version?.diff_from_parent}
          >
            Diff
          </button>
        </div>
        <button type="button" className="btn btn--ghost btn--sm" onClick={copy}>
          {copied ? "Copied" : "Copy"}
        </button>
        <button type="button" className="btn btn--ghost btn--sm" onClick={download}>
          Download
        </button>
      </div>

      {version?.modification_reason && (
        <p className="hint" style={{ marginBottom: "var(--s-3)" }}>
          <strong className="muted">Intent:</strong> {version.modification_reason}
          {version.agent ? ` · ${version.agent}` : ""}
        </p>
      )}

      {staleNotice && (
        <div className="banner banner--info" style={{ marginBottom: "var(--s-3)" }}>
          <span className="banner__icon" aria-hidden="true">
            i
          </span>
          <div>
            Source text is only returned for the latest version. Showing the latest code; the
            &ldquo;Diff&rdquo; tab shows what this attempt changed.
          </div>
        </div>
      )}

      {mode === "diff" && version?.diff_from_parent ? (
        <DiffLines diff={version.diff_from_parent} />
      ) : (
        <CodeLines code={code} />
      )}
    </div>
  );
}
