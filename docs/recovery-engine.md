# Runtime-Guided Adaptive Recovery Engine

## 1. Differentiated Recovery vs. Blind Regeneration

Most existing coding agents implement a naive recovery loop:
```python
if error:
    prompt = f"Here is the error: {stderr}. Please fix it."
    code = llm.generate(prompt)
```
This naive approach frequently fails because:
1. LLMs hallucinate unrelated rewrites that break working sections of code.
2. Circular error loops occur where the LLM oscillates between two incorrect syntax variants.
3. Complex errors (e.g. DataFrame column casing or OOM) require specialized remediation strategies.

ReRun replaces this with **Differentiated, Targeted Recovery**.

---

## 2. 17-Class Error Taxonomy

The runtime observer deterministically categorizes failures into 17 distinct
classes (`app/schemas/enums.py::ErrorType`). Every class is reachable: fifteen are
matched from patterns or exit codes, and `LOGIC_ERROR` / `UNKNOWN_ERROR` are the
non-zero-exit and catch-all fallbacks.

| Class | Trigger / Pattern | Targeted Remediation Strategy |
|---|---|---|
| `SYNTAX_ERROR` | `SyntaxError`, `IndentationError`, `TabError` | AST token inspection and minimal punctuation correction. |
| `IMPORT_ERROR` | `ModuleNotFoundError`, `ImportError` | Replace with standard library equivalent or approved dependency. |
| `DEPENDENCY_ERROR` | `Could not find a version that satisfies`, `No matching distribution`, `VersionConflict` | Change the declared dependency instead of the code. |
| `NAME_ERROR` | `NameError`, `UnboundLocalError` | Define the missing symbol or fix the reference. |
| `TYPE_ERROR` | `TypeError` | Coerce or adapt the mismatched operand types. |
| `VALUE_ERROR` | `ValueError` | Guard the input range or parse defensively. |
| `KEY_ERROR` | `KeyError` (common in pandas DataFrames) | Column normalization (`df.columns.str.lower()`) and dynamic column matching. |
| `INDEX_ERROR` | `IndexError` | Bounds-check indexing and empty collections. |
| `FILE_ERROR` | `FileNotFoundError`, `PermissionError`, `IsADirectoryError` | Use the real input path; uploaded inputs live under `inputs/`. |
| `NETWORK_ERROR` | `ConnectionError`, `socket.gaierror`, `Network is unreachable` | Remove egress (the sandbox blocks it) or handle offline data. |
| `TIMEOUT` | Duration > `MAX_EXECUTION_TIME`, exit code 124 | Replace nested loops with vectorized NumPy/Pandas operations or chunked streams. |
| `MEMORY_LIMIT` | OOM killed, exit code 137, `MemoryError` | Stream processing, downcasting dtypes, deleting intermediates. |
| `CPU_LIMIT` | `CPU time limit exceeded` | Reduce compute; precompute or sample. |
| `SECURITY_VIOLATION` | Prohibited import or call | Hard stop; terminates task immediately. |
| `OUTPUT_ERROR` | Missing, empty, corrupt or unused-input deliverable (false success) | Produce the requested artifact from the supplied data. |
| `LOGIC_ERROR` | Non-zero exit with no recognised signature | Fallback diagnosis; repair the underlying logic. |
| `UNKNOWN_ERROR` | Anything unmatched | Conservative fallback; requires human inspection. |

### Validation is not "exit code 0"

`TaskValidationAgent` verifies the *result*, not the exit status:

1. every required deliverable exists and is plausible for its type (a PNG must
   carry a PNG header; a CSV may legitimately be two lines);
2. files the user explicitly named with an output verb ("generate report.md") are
   required even if the planner omitted them;
3. requested calculations appear in stdout;
4. when inputs were uploaded, the final program must reference them — a chart
   rendered from invented sample data fails as a false success.

---

## 3. Anti-Looping & Repeated Failure Avoidance

The Master Agent maintains `TaskContext.repeated_error_counts` and `consecutive_identical_errors`.

If the same error signature recurs consecutively:
1. The Master Agent flags `is_repeated_failure() == True`.
2. The Recovery Agent receives a critical alert:
   ```text
   REPEATED FAILURE DETECTED: The last 2 attempts failed with KeyError.
   Do not repeat the previous patch. Implement an alternative strategy or request replanning.
   ```
3. If the Recovery Agent signals `needs_replan: True`, the Master Agent transitions to `REPLANNING`, triggering the Planner Agent to decompose the subtasks differently.
