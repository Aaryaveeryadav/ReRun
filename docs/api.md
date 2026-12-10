# ReRun REST & WebSocket API Specification

## 1. REST Endpoints

### 1.1 Submit Task
`POST /api/tasks`
- **Status Code**: `202 Accepted`
- **Request Body**:
  ```json
  {
    "prompt": "Analyze sales.csv, calculate monthly revenue, and generate sales_chart.png",
    "max_retries": 3,
    "network_policy": "DISABLED"
  }
  ```
- **Response**:
  ```json
  {
    "task_id": "9a0b2ef5-bf9e-43b8-ae0a-247625629f4f",
    "status": "accepted",
    "state": "RECEIVED",
    "message": "Task received and queued for autonomous planning and execution."
  }
  ```

### 1.2 Get Task Detail
`GET /api/tasks/{task_id}`
- **Response**:
  ```json
  {
    "task_id": "9a0b2ef5-bf9e-43b8-ae0a-247625629f4f",
    "prompt": "Analyze sales.csv, calculate monthly revenue, and generate sales_chart.png",
    "state": "COMPLETED",
    "current_attempt": 2,
    "max_retries": 3,
    "created_at": "2026-09-08T11:20:00Z",
    "completed_at": "2026-09-08T11:20:04Z",
    "total_duration_sec": 4.12,
    "validation_passed": true,
    "validation_score": 1.0,
    "artifacts": [
      {
        "filename": "sales_chart.png",
        "file_type": "image/png",
        "file_size_bytes": 27913,
        "storage_path": "/app/artifacts_store/.../sales_chart.png"
      }
    ],
    "code_versions": [
      {
        "version": 1,
        "version_tag": "attempt_1",
        "modification_reason": "Initial generation from plan"
      },
      {
        "version": 2,
        "version_tag": "attempt_2",
        "modification_reason": "Repair KEY_ERROR: Normalized dataframe columns",
        "diff_from_parent": "@@ -14,2 +14,3 @@\n+df.columns = [c.lower() for c in df.columns]"
      }
    ]
  }
  ```

Additional fields on the task detail payload (used by the dashboard's
"Inputs, Runs & Verification Detail" panel):

| Field | Meaning |
|---|---|
| `uploads[]` | `{upload_id, filename, size_bytes}` attached to the task (no paths) |
| `executions[]` | per-attempt `exit_code`, `duration_ms`, `oom_killed`, `timeout`, 600-char stdout/stderr excerpts |
| `validation_passed` / `validation_score` | result of the semantic validator |
| `validation_failures[]` | human-readable reasons a run did **not** count as success |


### 1.3 Cancel Task (Human Override)
`POST /api/tasks/{task_id}/cancel`
- **Response**:
  ```json
  {
    "task_id": "9a0b2ef5-bf9e-43b8-ae0a-247625629f4f",
    "status": "cancelled",
    "message": "Task cancellation signal sent."
  }
  ```

### 1.4 Download Artifact
`GET /api/artifacts/{task_id}/{filename}`
- Securely serves binary or text artifacts without exposing host filesystem paths.

---

### 1.5 Upload a Data File

`POST /api/uploads` (multipart/form-data, field `file`)

```bash
curl -F "file=@sales.csv" http://localhost:8000/api/uploads
```

| Field | Meaning |
|---|---|
| `upload_id` | Server-generated id (32 hex chars) |
| `filename` | Sanitised basename actually stored |
| `size_bytes` / `content_type` | Validated size and derived MIME type |
| `profile` | Bounded description (columns/dtypes/preview, JSON structure, or text excerpt) |

Errors: `400` unsupported type, empty file, invalid name; `413` over
`MAX_UPLOAD_SIZE_BYTES`. No filesystem path is ever returned.

Related endpoints:
- `GET /api/uploads/limits` — accepted extensions and maximum size.
- `GET /api/uploads` — recent uploads.
- `GET /api/uploads/{upload_id}` — one upload.
- `DELETE /api/uploads/{upload_id}` — remove record and file.
- `POST /api/tasks/upload` — legacy alias of `POST /api/uploads`.

Pass `upload_ids` (a list) in the task submission body to make the files
available to the sandbox as read-only `inputs/<name>`.

### 1.6 Persistent Task Memory

`GET /api/memory?limit=25&offset=0&status=VALIDATED`
- Returns the reuse cache plus aggregate statistics.
  ```json
  {
    "entries": [
      {
        "id": "f1a0949c-3bcf-4c0d-aada-bf159325773e",
        "task_key": "1b2d…",
        "prompt": "Analyze sales.csv, calculate monthly revenue, and generate sales_chart.png",
        "project_key": "rerun-default",
        "language": "python",
        "runtime_version": "3.11",
        "dependencies": ["matplotlib", "pandas"],
        "constraints": {"network_policy": "DISABLED", "max_execution_time": 30},
        "input_files": [],
        "validation_passed": true,
        "status": "VALIDATED",
        "reuse_count": 1,
        "artifacts": [{"filename": "sales_chart.png", "file_type": "image/png"}]
      }
    ],
    "stats": {"total_entries": 1, "validated_entries": 1, "stale_entries": 0,
              "total_reuses": 1, "tokens_saved_estimate": null}
  }
  ```

`GET /api/memory/{entry_id}`
- Single entry including `source_code` and the stored validation evidence.

`POST /api/memory/{entry_id}/invalidate`
- Operator override: marks the entry `REJECTED`. A rejected entry can never be reused.

`GET /api/tasks/{task_id}` additionally reports solution provenance:
  ```json
  {
    "reused_from_memory": true,
    "memory": {
      "decision": "hit",
      "entry_id": "f1a0949c-3bcf-4c0d-aada-bf159325773e",
      "match_type": "exact",
      "reuse_succeeded": true,
      "reuse_failed": false,
      "stored_entry_id": null,
      "tokens_saved_estimate": null,
      "required_generation": false
    }
  }
  ```

See [task-memory.md](task-memory.md) for the reuse decision rule.

## 2. Real-Time Streaming APIs

### 2.1 Task WebSocket Stream
`WS /api/ws/tasks/{task_id}`
Pushes real-time execution events directly to connected frontends:
```json
{
  "task_id": "9a0b2ef5-bf9e-43b8-ae0a-247625629f4f",
  "type": "state_transition",
  "state": "EXECUTING",
  "attempt": 1,
  "agent": "master_agent",
  "timestamp": "2026-09-08T11:20:02Z",
  "details": { "reason": "Executing code in sandbox" }
}
```
