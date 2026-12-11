/**
 * Helpers for the provider settings view.
 *
 * The `.env` builder exists because that file is the one thing people cannot
 * find: it does not ship with the repo (it holds secrets) and dotfiles are
 * hidden by default in most file managers. Generating it here, in the browser,
 * gives a correct file without the key ever leaving the machine.
 */

export const KEY_ENV_VAR = {
  openai: "OPENAI_API_KEY",
  gemini: "GEMINI_API_KEY",
};

export const BASE_URL_ENV_VAR = {
  openai: "OPENAI_BASE_URL",
  gemini: "GEMINI_BASE_URL",
  ollama: "OLLAMA_BASE_URL",
};

/** Quotes a value when a dotenv parser would otherwise mis-read it. */
export function envValue(value) {
  const text = String(value ?? "");
  if (text === "") return "";
  return /[\s#"']/.test(text) ? `"${text.replace(/"/g, '\\"')}"` : text;
}

/**
 * Builds the `.env` file for a provider configuration.
 *
 * Blank secrets become a commented placeholder rather than an empty assignment,
 * so the file is still usable as a template before a key exists.
 */
export function buildEnvFile({ provider, apiKey = "", model = "", baseUrl = "", adminToken = "" } = {}) {
  const id = String(provider || "mock").toLowerCase();
  const keyVar = KEY_ENV_VAR[id];
  const lines = [
    "# ReRun backend configuration",
    "# Place this file at the repository root, next to run.py, then restart the backend.",
    "",
    `LLM_PROVIDER=${id}`,
  ];

  if (keyVar) {
    lines.push(apiKey ? `${keyVar}=${envValue(apiKey)}` : `# ${keyVar}=<paste your ${id} API key here>`);
  }
  if (model) lines.push(`LLM_MODEL=${envValue(model)}`);

  const baseVar = BASE_URL_ENV_VAR[id];
  if (baseVar && baseUrl) lines.push(`${baseVar}=${envValue(baseUrl)}`);
  if (baseVar && !baseUrl && id === "ollama") {
    lines.push(`# ${baseVar}=http://localhost:11434`);
  }

  if (adminToken) {
    lines.push("", "# Enables the in-app settings panel on your own backend.", `RERUN_ADMIN_TOKEN=${envValue(adminToken)}`);
  } else {
    lines.push(
      "",
      "# Optional: lets the dashboard apply a key at runtime instead of editing this file.",
      "# RERUN_ADMIN_TOKEN=<pick a long random string>"
    );
  }

  return `${lines.join("\n")}\n`;
}

/** Triggers a local download. No network call: the text is built in the page. */
export function downloadTextFile(filename, text) {
  if (typeof document === "undefined") return false;
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  // Give the browser a tick to start the download before releasing the object.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}
