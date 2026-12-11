/**
 * Render smoke check: builds the app for SSR and asserts
 *   1. the product shell renders without crashing,
 *   2. backend-shaped data actually drives the widgets.
 */
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const entry = resolve(here, "../dist-ssr/entry-server.js");

const { render, renderFixtures, renderSettings } = await import(entry);

const problems = [];

function expect(haystack, needles, label) {
  for (const needle of needles) {
    if (!haystack.includes(needle)) problems.push(`${label}: missing "${needle}"`);
  }
  if (/undefined|NaN|\[object Object\]/.test(haystack)) {
    problems.push(`${label}: rendered markup contains undefined/NaN/[object Object]`);
  }
}

const shell = render();
expect(shell, ["ReRun", "Workspace", "Task memory", "Benchmarks", "New task", "Dispatch task", "Skip to content"], "shell");

const fixtures = renderFixtures();
expect(
  fixtures,
  [
    'aria-current="step"',          // running stage is announced
    "Executing in sandbox",         // real state label
    "attempt 2 / 3",                // attempt counter from the API
    "sales_chart.png was not produced", // validator failures are surfaced
    "false success detected",       // completed-but-unvalidated is called out
    "summary.csv",                  // artifacts listed
    "sales.csv",                    // upload listed
    "read-only",                    // upload is marked read-only
    "exit 0",                       // execution record
  ],
  "fixtures"
);

const settings = renderSettings();
expect(
  settings,
  [
    "Model provider",
    "Make it permanent with a .env file",
    "Download .env",
    "LLM_PROVIDER=openai",        // the generated file is real content
    "openai API key here",        // placeholder when no key has been typed
  ],
  "settings"
);

// The running stage must be the Execute step, not merely "some" step.
const activeStage = fixtures.match(/data-status="active"[^>]*>[\s\S]{0,400}?stage__label">([^<]+)</);
if (!activeStage || activeStage[1] !== "Execute") {
  problems.push(`fixtures: active stage is "${activeStage?.[1] || "none"}", expected "Execute"`);
}

if (problems.length) {
  console.error("render check failed:\n - " + problems.join("\n - "));
  process.exit(1);
}

const text = shell.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
console.log(`render check passed — shell ${shell.length} chars, fixtures ${fixtures.length} chars`);
console.log(`shell text: ${text.slice(0, 110)}…`);
