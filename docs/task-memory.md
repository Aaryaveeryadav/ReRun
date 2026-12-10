# Persistent Task Memory

## 1. Motivation

ReRun's lifecycle (`PLAN → GENERATE → SECURE → EXECUTE → OBSERVE → VALIDATE`) is
expensive: the planner and coder are the two dominant LLM calls. Most real usage
is repetitive — the same analysis script, re-run on a new day, for the same
project. Persistent task memory lets ReRun **reuse a previously validated
solution** instead of paying for planning and generation again.

The reuse decision is deliberately conservative:

> Reuse a stored solution **only** when it was validated successfully, its project
> context is compatible, and the incoming task is an exact normalized match (or,
> where a supported local mechanism exists, a near-duplicate with similarity
> ≥ 0.92). Otherwise run the normal pipeline.

A reused solution is **never trusted blindly**. It is re-inspected by the static
AST policy engine, re-executed in the sandbox, re-observed, and re-validated by
the Task Validation Agent before it may be reported as success. Memory is a
cache of *candidate* solutions, not a cache of *verdicts*.

---

## 2. Where the lookup happens

```
RECEIVED
   │
   ├─ classify task (CODING / NORMAL)
   │
   └─► PLANNING                       ← memory lookup happens HERE,
        │                                before the planner or coder run
        ├─ HIT ─► PLAN_READY (plan restored from memory)
        │           └─► GENERATING (code from memory, no LLM call)
        │                 └─► SECURITY_CHECK ─► EXECUTING ─► OBSERVING ─► VALIDATING
        │                       │                                              │
        │                       ├─ blocked ─► mark STALE ─► REPLANNING        ├─ passed ─► COMPLETED
        │                       └─ failed / false success ─► mark STALE ──────┘
        │
        └─ MISS ─► normal planner + coder ─► ... ─► VALIDATING ─► save VALIDATED entry
```

Because the lookup runs inside `PLANNING`, the reuse path still uses the
documented FSM states — there is no hidden state and no shortcut around the
sandbox. `SECURITY_CHECK → REPLANNING` is a transition used *only* to abandon a
memory entry rejected by policy; freshly generated hostile code still
hard-blocks (`BLOCKED → FAILED`).

---

## 3. Storage

`TaskMemoryModel` (`task_memory` table) is created by the existing
`Base.metadata.create_all()` bootstrap, so it works unchanged on the configured
SQLite (`aiosqlite`) and PostgreSQL (`asyncpg`) databases.

| Column | Purpose |
|---|---|
| `task_key` | `sha256(normalized task)` — the indexed lookup key |
| `normalized_task`, `prompt` | normalized form + original task text |
| `project_key` | project identity (`settings.PROJECT_KEY`) |
| `language`, `runtime_version` | `python`, `3.11` |
| `dependencies_json` | packages the stored solution imports |
| `constraints_json` | network policy + CPU/memory/time ceilings at validation time |
| `input_files_json` | `[{filename, sha256}]` of the files the solution consumed |
| `context_fingerprint` | sha256 of the full context (dedupe key) |
| `source_code`, `entrypoint`, `plan_json` | the reusable solution |
| `artifacts_json` | artifact references (`filename`, `file_type`, `file_size_bytes`, `sha256_hash`) |
| `validation_passed`, `validation_score`, `validation_json` | validator evidence |
| `status` | `VALIDATED` / `STALE` / `REJECTED` / `UNVALIDATED` |
| `reuse_count`, `failure_count`, `last_failure_reason`, `last_used_at` | usage metadata |
| `generation_tokens` | tokens the original generation cost (if the provider reported usage) |
| `created_at`, `updated_at`, `last_validated_at` | timestamps |

Constraints: `UNIQUE(task_key, context_fingerprint)` plus
`INDEX(task_key, status)` keep lookup a single indexed point query.

**Only validated solutions are written.** `TaskMemoryService.save_solution()`
returns `None` unless `validation.passed` is true and
`validation.is_false_success` is false.

---

## 4. Normalization (exact matching)

`normalize_task()` applies limited, auditable steps only:

1. Unicode NFKC
2. `casefold()`
3. collapse whitespace runs and trim
4. strip trailing `.!?;:,`

Nothing semantic (no stop-word removal, no reordering), so two genuinely
different tasks cannot collide. `task_key()` = `sha256(normalized)`.

---

## 5. Context compatibility

`check_context_compatibility(stored, current)` is deterministic and offline. All
checks must pass; every rejection records a human-readable reason that is
streamed to the UI:

| Dimension | Rule |
|---|---|
| Project identity | `project_key` must match (case-insensitive) |
| Language | must match (`python`) |
| Runtime | `major.minor` must match |
| Dependencies | every dependency of the stored solution must still be importable (`importlib.util.find_spec`, with aliases for `Pillow → PIL`, `scikit-learn → sklearn`, …) |
| Task constraints | network policy must match exactly; current CPU/memory/time ceilings must be **≥** the ceilings the solution was validated under |
| Input files | the recorded `{filename, sha256}` set must match the current one exactly — a changed dataset invalidates the solution |

A stricter sandbox now than when the solution was validated is treated as
incompatible (it may now fail), and a looser network policy is treated as
incompatible (the solution was never proven under it).

---

## 6. Semantic similarity (≥ 0.92)

This repository ships **no** embedding model, vector store, or external
similarity service, and none is added — adding a paid model purely for matching
is explicitly out of scope.

The near-duplicate branch is therefore inert by default: with no
`similarity_fn` configured, lookup reports
`"no semantic-similarity mechanism configured; exact matching only"` and only
exact normalized matches are reused.

The rule itself is implemented and testable: `TaskMemoryService(similarity_fn=...)`
accepts a local, deterministic scorer, and reuse requires
`score >= settings.MEMORY_MIN_SIMILARITY` (default `0.92`) **and** a compatible
context. A near-duplicate search is bounded to the most recent
`MEMORY_MAX_CANDIDATES` validated entries, never a full table scan.

---

## 7. Re-verification and invalidation

A cache hit goes through the same verification pipeline as fresh code:

1. `SECURITY_CHECK` — AST policy engine
2. `EXECUTING` — Docker sandbox (or the opt-in local fallback)
3. `OBSERVING` — `RuntimeObserver` + 15-class error classifier
4. `VALIDATING` — `TaskValidationAgent` against the restored plan's expected outputs

If any step fails, the orchestrator:

* marks the entry `STALE` with the failure reason and increments `failure_count`
* emits `memory_reuse_failed` + `memory_invalidated` (visible in the live trace)
* **never** returns that code as a verified solution
* unwinds the FSM (`ANALYZING_FAILURE`/`TIMEOUT`/`SECURITY_CHECK → REPLANNING → PLANNING`)
  and runs the normal generate → execute → repair → validate loop

Because the final success is written back through the dedupe path, the same row
is refreshed with the working solution — the cache self-heals instead of
accumulating dead entries.

Failed reuse also consumes one attempt of the task's `max_retries` budget, so a
pathological cache cannot cause unbounded work.

---

## 8. Token savings

`generation_tokens` is recorded from `LLMResponse.tokens_used`, which
`OpenAIProvider` and `GeminiProvider` populate from the provider's usage report.
On reuse, `tokens_saved_estimate` is that value — or `null` when the provider
reported nothing (the deterministic mock provider reports `0`, so benchmarks and
tests show `null` rather than an invented figure).

---

## 9. API and UI

| Endpoint | Purpose |
|---|---|
| `GET /api/memory?limit=&offset=&status=` | inventory + aggregate stats |
| `GET /api/memory/{id}` | one entry including `source_code` and validation evidence |
| `POST /api/memory/{id}/invalidate` | operator override → `REJECTED` (never reused) |
| `GET /api/tasks/{id}` | now returns `reused_from_memory` and a `memory` block |

WebSocket events: `memory_lookup`, `memory_hit`, `memory_miss`,
`memory_reuse_succeeded`, `memory_reuse_failed`, `memory_stored`,
`memory_invalidated`. The dashboard renders `MemoryIndicator` above the
workspace, and reused code appears in the code viewer with agent `task_memory`.

`memory` block example:

```json
{
  "decision": "hit",
  "entry_id": "f1a0949c-…",
  "match_type": "exact",
  "reuse_succeeded": true,
  "reuse_failed": false,
  "stored_entry_id": null,
  "tokens_saved_estimate": null,
  "required_generation": false
}
```

---

## 10. Configuration

| Env var | Default | Meaning |
|---|---|---|
| `PROJECT_KEY` | `rerun-default` | project identity; set per project |
| `MEMORY_ENABLED` | `true` | master switch |
| `MEMORY_MAX_CANDIDATES` | `25` | bounded candidate window per lookup |
| `MEMORY_MIN_SIMILARITY` | `0.92` | near-duplicate threshold |
| `MEMORY_SEMANTIC_REUSE_ENABLED` | `false` | enables the near-duplicate branch when a local scorer is injected |

Security posture is unchanged: memory never bypasses the AST policy engine, the
sandbox, the resource ceilings, or task validation.

---

## 11. Tests

`backend/tests/unit/test_task_memory.py`

* normalization stability / non-collision
* every compatibility dimension (project, language, runtime, dependency, network
  policy, stricter limits, input-file hash)
* unvalidated solutions are never stored
* dedupe (one row per task + context, updated in place)
* `STALE` entries are retained but never reused
* usage metadata (`reuse_count`) updates on reuse
* similarity threshold: no mechanism → exact only; 0.91 → reject; 0.95 → reuse;
  incompatible context → reject
* token estimate requires reported usage

`backend/tests/integration/test_memory_reuse.py`

* exact match skips planner and coder (both are patched to fail if called)
* context mismatch (different project key) prevents reuse
* unvalidated memory is rejected, and a fresh validated entry is stored instead
* persistence across database sessions
* reused code that fails execution → stale + fallback to generation
* reused code that fails validation → stale + fallback, never reported verified
* reused code rejected by security → quarantined, never executed
* API exposes reuse status and the memory inventory
