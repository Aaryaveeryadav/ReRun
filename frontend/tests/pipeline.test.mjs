import test from "node:test";
import assert from "node:assert/strict";
import {
  PIPELINE_STAGES,
  describeEventDetails,
  describeState,
  formatBytes,
  formatDuration,
  isTerminalState,
  stageStatuses,
  stagesFromEvents,
} from "../src/lib/pipeline.js";

test("every pipeline stage maps to at least one backend state", () => {
  assert.equal(PIPELINE_STAGES.length, 9);
  for (const stage of PIPELINE_STAGES) {
    assert.ok(Array.isArray(stage.states) && stage.states.length > 0, stage.id);
  }
});

test("a running task marks earlier stages done and later stages pending", () => {
  const stages = stageStatuses("EXECUTING");
  const byId = Object.fromEntries(stages.map((stage) => [stage.id, stage.status]));
  assert.equal(byId.understand, "done");
  assert.equal(byId.plan, "done");
  assert.equal(byId.generate, "done");
  assert.equal(byId.secure, "done");
  assert.equal(byId.execute, "active");
  assert.equal(byId.observe, "pending");
  assert.equal(byId.validate, "pending");
});

test("a completed task only marks stages it actually reached", () => {
  const reached = ["understand", "plan", "generate", "secure", "execute", "observe", "validate"];
  const stages = stageStatuses("COMPLETED", { reachedStages: reached });
  const byId = Object.fromEntries(stages.map((stage) => [stage.id, stage.status]));
  assert.equal(byId.validate, "done");
  assert.equal(byId.diagnose, "done"); // reached implicitly before validate
});

test("a failed task never shows the failing stage as complete", () => {
  const stages = stageStatuses("FAILED", {
    reachedStages: ["understand", "plan", "generate"],
    failedStage: "execute",
  });
  const byId = Object.fromEntries(stages.map((stage) => [stage.id, stage.status]));
  assert.equal(byId.execute, "failed");
  assert.equal(byId.validate, "pending");
  assert.ok(!Object.values(byId).includes("active"));
});

test("persisted events reconstruct the stages a task passed through", () => {
  const reached = stagesFromEvents([
    { type: "task_created" },
    { type: "plan_generated" },
    { type: "code_generated" },
    { type: "security_check_passed" },
    { type: "execution_finished" },
    { type: "validation_result" },
  ]);
  assert.deepEqual(reached, ["understand", "plan", "generate", "secure", "execute", "validate"]);
});

test("real event payloads render one readable line", () => {
  assert.equal(
    describeEventDetails({ failures: ["sales_chart.png was not produced"] }),
    "sales_chart.png was not produced"
  );
  assert.equal(describeEventDetails({ reason: "Semantic validation passed" }), "Semantic validation passed");
  assert.equal(describeEventDetails({}), "");
  assert.equal(describeEventDetails(null), "");
});

test("terminal states are detected", () => {
  for (const state of ["COMPLETED", "FAILED", "BLOCKED", "CANCELLED", "TIMEOUT"]) {
    assert.equal(isTerminalState(state), true, state);
  }
  assert.equal(isTerminalState("EXECUTING"), false);
});

test("state labels stay human readable", () => {
  assert.equal(describeState("EXECUTING").label, "Executing in sandbox");
  assert.equal(describeState("COMPLETED").tone, "success");
  assert.equal(describeState("BLOCKED").tone, "danger");
});

test("byte and duration formatting is bounded", () => {
  assert.equal(formatBytes(0), "0 B");
  assert.equal(formatBytes(1536), "1.5 KB");
  assert.equal(formatDuration(0.25), "250 ms");
  assert.equal(formatDuration(75), "1m 15s");
  assert.equal(formatBytes(null), "—");
});
