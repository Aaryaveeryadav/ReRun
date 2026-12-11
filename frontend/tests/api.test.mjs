import test from "node:test";
import assert from "node:assert/strict";

// api.js reads import.meta.env lazily and falls back to localhost in Node.
const { fetchTask, fetchHealth, ApiError } = await import("../src/services/api.js");

function stubFetch(impl) {
  const original = globalThis.fetch;
  globalThis.fetch = impl;
  return () => {
    globalThis.fetch = original;
  };
}

const htmlResponse = () =>
  new Response("<!doctype html><html></html>", {
    status: 200,
    headers: { "content-type": "text/html" },
  });

test("a static host returning HTML is reported as 'no API', not a JSON crash", async () => {
  const restore = stubFetch(async () => htmlResponse());
  try {
    await assert.rejects(fetchTask("abc"), (err) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.kind, "no-api");
      assert.match(err.message, /VITE_API_BASE_URL/);
      return true;
    });
    await assert.rejects(fetchHealth(), (err) => err.kind === "no-api");
  } finally {
    restore();
  }
});

test("an unreachable host is reported as a network error", async () => {
  const restore = stubFetch(async () => {
    throw new TypeError("Failed to fetch");
  });
  try {
    await assert.rejects(fetchTask("abc"), (err) => {
      assert.equal(err.kind, "network");
      assert.match(err.message, /Cannot reach the ReRun backend/);
      return true;
    });
  } finally {
    restore();
  }
});

test("API error details survive as an http error", async () => {
  const restore = stubFetch(
    async () =>
      new Response(JSON.stringify({ detail: "Task 'abc' not found." }), {
        status: 404,
        headers: { "content-type": "application/json" },
      })
  );
  try {
    await assert.rejects(fetchTask("abc"), (err) => {
      assert.equal(err.kind, "http");
      assert.equal(err.status, 404);
      assert.equal(err.message, "Task 'abc' not found.");
      return true;
    });
  } finally {
    restore();
  }
});

test("a successful JSON response is parsed", async () => {
  const restore = stubFetch(
    async () =>
      new Response(JSON.stringify({ task_id: "abc", state: "COMPLETED" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      })
  );
  try {
    assert.deepEqual(await fetchTask("abc"), { task_id: "abc", state: "COMPLETED" });
  } finally {
    restore();
  }
});
