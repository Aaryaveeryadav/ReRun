import test from "node:test";
import assert from "node:assert/strict";

import { buildEnvFile, envValue, KEY_ENV_VAR, BASE_URL_ENV_VAR } from "../src/lib/providerSetup.js";

test("builds an OpenAI .env with the key in place", () => {
  const text = buildEnvFile({ provider: "openai", apiKey: "sk-test-123", model: "gpt-4.1-mini" });
  assert.match(text, /^LLM_PROVIDER=openai$/m);
  assert.match(text, /^OPENAI_API_KEY=sk-test-123$/m);
  assert.match(text, /^LLM_MODEL=gpt-4\.1-mini$/m);
  assert.ok(!text.includes("GEMINI_API_KEY"), "should not mention another provider's variable");
});

test("gemini keys use the gemini variable, not openai's", () => {
  assert.equal(KEY_ENV_VAR.gemini, "GEMINI_API_KEY");
  const text = buildEnvFile({ provider: "gemini", apiKey: "AIza-test" });
  assert.match(text, /^GEMINI_API_KEY=AIza-test$/m);
  assert.ok(!text.includes("OPENAI_API_KEY"));
});

test("a missing key leaves a commented placeholder instead of an empty assignment", () => {
  const text = buildEnvFile({ provider: "openai" });
  assert.match(text, /# OPENAI_API_KEY=<paste your openai API key here>/);
  assert.ok(!/^OPENAI_API_KEY=/m.test(text));
});

test("only the selected provider's base URL variable is written", () => {
  assert.equal(BASE_URL_ENV_VAR.openai, "OPENAI_BASE_URL");
  const text = buildEnvFile({
    provider: "openai",
    apiKey: "sk-x",
    baseUrl: "https://proxy.example.com/v1",
  });
  assert.match(text, /^OPENAI_BASE_URL=https:\/\/proxy\.example\.com\/v1$/m);
  assert.ok(!text.includes("OLLAMA_BASE_URL"));
});

test("mock disables key and base-url lines entirely", () => {
  const text = buildEnvFile({ provider: "mock" });
  assert.match(text, /^LLM_PROVIDER=mock$/m);
  assert.ok(!text.includes("API_KEY="));
});

test("admin token is optional and documented when absent", () => {
  const withToken = buildEnvFile({ provider: "openai", apiKey: "sk-x", adminToken: "s3cret-token" });
  assert.match(withToken, /^RERUN_ADMIN_TOKEN=s3cret-token$/m);

  const withoutToken = buildEnvFile({ provider: "openai", apiKey: "sk-x" });
  assert.ok(!/^RERUN_ADMIN_TOKEN=/m.test(withoutToken));
  assert.match(withoutToken, /# RERUN_ADMIN_TOKEN=<pick a long random string>/);
});

test("values containing spaces or quotes are quoted for dotenv parsers", () => {
  assert.equal(envValue("plain-value"), "plain-value");
  assert.equal(envValue(""), "");
  assert.equal(envValue("has space"), '"has space"');
  assert.equal(envValue('say "hi"'), '"say \\"hi\\""');
  assert.equal(envValue("with#hash"), '"with#hash"');

  const text = buildEnvFile({ provider: "openai", apiKey: "sk-a b" });
  assert.match(text, /^OPENAI_API_KEY="sk-a b"$/m);
});

test("file ends with exactly one newline", () => {
  const text = buildEnvFile({ provider: "openai", apiKey: "sk-x" });
  assert.ok(text.endsWith("\n"));
  assert.ok(!text.endsWith("\n\n"));
});
