# Task-Level Semantic Validation & False-Success Detection

## 1. Core Principle: Exit Code 0 ≠ Task Success

A major vulnerability in autonomous code-generation benchmarks is the conflation of **Execution Success** with **Task Completion**.

Consider the following Python script:
```python
import pandas as pd
print("Loaded sales data successfully.")
# The user asked for a monthly revenue bar chart, but the script omitted plt.savefig()
```
- **Exit Code**: `0`
- **Stderr**: `""`
- **Naive Agent Assessment**: "Task Completed Successfully!"
- **Actual Result**: **Failure** (No chart deliverable was created).

ReRun explicitly classifies this condition as:
$$\text{EXECUTION\_SUCCESS} + \text{TASK\_FAILURE} \Longrightarrow \text{FALSE SUCCESS}$$

---

## 2. Validation Architecture

```mermaid
graph TD
    Exec[Execution Exits 0] --> Val[Task Validation Agent]
    
    subgraph Validation Evaluation
        Val --> CheckFiles[Check Required Deliverables: sales_chart.png]
        Val --> CheckSize[Check File Size > 200 bytes]
        Val --> CheckStdout[Check Numerical Aggregations in Output]
    end
    
    CheckFiles --> Result{All Checks Pass?}
    CheckSize --> Result
    CheckStdout --> Result
    
    Result -->|YES| Pass[State: COMPLETED]
    Result -->|NO| FalseSuccess[Flag: is_false_success = True]
    
    FalseSuccess --> Master[Master Agent Decision Node]
    Master --> Repair[State: ANALYZING_FAILURE -> REPAIRING]
```

---

## 3. Semantic Verification Rules

1. **Artifact Existence Check**:
   - Compares generated workspace files against planned deliverables (`sales_chart.png`, `summary.json`, etc.).
2. **Deliverable Integrity Check**:
   - File size must exceed minimum threshold (e.g. valid PNG > 500 bytes; prevents 0-byte corrupt files).
3. **Calculation Presence Check**:
   - Validates that runtime stdout contains quantitative outputs matching requested metrics (e.g. monthly revenue totals).
4. **Scoring Function**:
   - Score $\in [0.0, 1.0]$. Each failure reduces score by $0.4$. A score of $1.0$ is required for completion.

## Deliverable verification (added for uploaded inputs)

Execution success is decided by exit code 0; **task success is not**. The
validator additionally requires:

| Check | Failure example |
|---|---|
| Required deliverable exists | plan says `sales_chart.png`, no file produced |
| Size is plausible *for the format* | 3-byte PNG; a 107-byte CSV is fine |
| Binary signature matches | `sales_chart.png` starts with `not a png` |
| Prompt-named outputs exist | "generate report.md" but no `report.md` |
| Requested calculations appear in stdout | "monthly revenue" with no numbers |
| Uploaded inputs are actually referenced | chart rendered from invented sample data |

The last check exists because a task can exit 0, emit a valid PNG, and still be
wrong: the sandbox may never have opened the user's file. In that case the task
fails with an explicit message naming the unused inputs, instead of reporting a
fabricated success.
