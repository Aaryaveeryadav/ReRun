"""Bounded profiling of uploaded data files for LLM context.

The model never receives the dataset: it receives a small, deterministic summary
(columns, types, a few preview rows, a truncated excerpt). Generated code reads
the real file inside the sandbox.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

#: Hard caps that keep prompts small no matter how large the upload is.
MAX_PREVIEW_ROWS = 5
MAX_PREVIEW_COLUMNS = 12
MAX_CELL_CHARS = 60
MAX_TEXT_CHARS = 1200
MAX_JSON_KEYS = 15
MAX_LIST_SAMPLE = 3
SAMPLE_BYTES = 256 * 1024


def build_profile(path: Path, original_name: str) -> Dict[str, Any]:
    """Returns a JSON-serialisable profile plus a compact prompt hint."""
    suffix = path.suffix.lower()
    profile: Dict[str, Any] = {
        "filename": original_name,
        "kind": _kind_for(suffix),
        "size_bytes": path.stat().st_size,
        "warnings": [],
    }

    try:
        if suffix == ".csv":
            profile.update(_profile_tabular(original_name, path))
        elif suffix == ".xlsx":
            profile.update(_profile_excel(original_name, path))
        elif suffix == ".json":
            profile.update(_profile_json(path))
        else:
            profile.update(_profile_text(path))
    except Exception as exc:  # unreadable/corrupt file: never fail the upload
        profile["warnings"].append(f"Preview unavailable: {type(exc).__name__}: {exc}")

    profile["prompt_hint"] = _render_hint(profile)
    return profile


def _kind_for(suffix: str) -> str:
    return {
        ".csv": "table",
        ".xlsx": "table",
        ".json": "json",
        ".txt": "text",
        ".md": "markdown",
        ".markdown": "markdown",
    }.get(suffix, "unknown")


def _profile_tabular(name: str, path: Path) -> Dict[str, Any]:
    import pandas as pd

    frame = pd.read_csv(path, nrows=200)
    preview = _frame_preview(frame)
    row_count = _count_rows(path)
    return {
        "columns": [
            {"name": str(col), "dtype": str(dtype)} for col, dtype in frame.dtypes.items()
        ][:MAX_PREVIEW_COLUMNS],
        "row_count": row_count,
        "row_count_is_exact": row_count is not None,
        "preview": preview,
        "table": name,
    }


def _profile_excel(name: str, path: Path) -> Dict[str, Any]:
    import pandas as pd

    book = pd.ExcelFile(path)
    sheet = book.sheet_names[0]
    frame = pd.read_excel(path, sheet_name=sheet, nrows=200)
    return {
        "columns": [
            {"name": str(col), "dtype": str(dtype)} for col, dtype in frame.dtypes.items()
        ][:MAX_PREVIEW_COLUMNS],
        "row_count": int(len(frame)) or None,
        "row_count_is_exact": False,
        "preview": _frame_preview(frame),
        "sheet_names": book.sheet_names[:MAX_JSON_KEYS],
        "sheet": sheet,
        "table": name,
    }


def _frame_preview(frame) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for _, row in frame.head(MAX_PREVIEW_ROWS).iterrows():
        record = {}
        for key, value in list(row.items())[:MAX_PREVIEW_COLUMNS]:
            record[str(key)] = _trim(value)
        rows.append(record)
    return rows


def _profile_json(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        raw = handle.read(SAMPLE_BYTES)
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {
            "structure": "invalid",
            "warnings": [f"Not valid JSON ({exc.msg} at line {exc.lineno})."],
            "sample": raw[:MAX_TEXT_CHARS],
        }

    structure: Dict[str, Any] = {"root_type": type(document).__name__}
    if isinstance(document, dict):
        structure["keys"] = list(document.keys())[:MAX_JSON_KEYS]
        structure["field_types"] = {
            str(key): type(value).__name__
            for key, value in list(document.items())[:MAX_JSON_KEYS]
        }
        structure["sample"] = _bounded_json(document)
    elif isinstance(document, list):
        structure["length"] = len(document)
        structure["item_types"] = sorted({type(item).__name__ for item in document})[:5]
        if document and isinstance(document[0], dict):
            structure["item_keys"] = list(document[0].keys())[:MAX_JSON_KEYS]
        structure["sample"] = _bounded_json(document[:MAX_LIST_SAMPLE])
    else:
        structure["sample"] = _bounded_json(document)
    return {"structure": structure}


def _profile_text(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        excerpt = handle.read(MAX_TEXT_CHARS)
    line_count = excerpt.count("\n")
    return {
        "excerpt": excerpt[:MAX_TEXT_CHARS],
        "excerpt_truncated": path.stat().st_size > len(excerpt.encode("utf-8", "ignore")),
        "line_count_sample": line_count or 1,
    }


def _bounded_json(value: Any) -> Any:
    """Truncates a nested JSON value to a prompt-sized sample."""
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= MAX_TEXT_CHARS:
        return value
    return text[:MAX_TEXT_CHARS] + "..."


def _trim(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\n", " ")
    return text[:MAX_CELL_CHARS]


def _count_rows(path: Path) -> int | None:
    """Counts CSV data rows without loading the file into memory."""
    try:
        with open(path, "rb") as handle:
            total = sum(1 for _ in handle)
        return max(total - 1, 0)
    except OSError:  # pragma: no cover - unreadable file
        return None


def _render_hint(profile: Dict[str, Any]) -> str:
    """Compact, prompt-friendly description of the file."""
    lines = [
        f"File: inputs/{profile['filename']} ({profile['kind']}, "
        f"{profile['size_bytes']} bytes)"
    ]

    columns = profile.get("columns")
    if columns:
        joined = ", ".join(f"{col['name']} ({col['dtype']})" for col in columns)
        lines.append(f"Columns: {joined}")
    if profile.get("row_count") is not None:
        suffix = "" if profile.get("row_count_is_exact") else "+"
        lines.append(f"Rows: {profile['row_count']}{suffix}")
    if profile.get("sheet"):
        lines.append(f"Sheet: {profile['sheet']}")

    preview = profile.get("preview")
    if preview:
        lines.append("Preview:")
        for row in preview[:MAX_PREVIEW_ROWS]:
            cells = ", ".join(f"{key}={value}" for key, value in row.items())
            lines.append(f"  {cells[:400]}")

    structure = profile.get("structure")
    if isinstance(structure, dict):
        if structure.get("keys"):
            lines.append(f"Top-level keys: {', '.join(map(str, structure['keys']))}")
        if structure.get("item_keys"):
            lines.append(f"Item keys: {', '.join(map(str, structure['item_keys']))}")
        if structure.get("length") is not None:
            lines.append(f"Array length: {structure['length']}")

    excerpt = profile.get("excerpt")
    if excerpt:
        lines.append(f"Excerpt: {excerpt.strip()[:MAX_TEXT_CHARS]}")

    for warning in profile.get("warnings", []):
        lines.append(f"Warning: {warning}")

    lines.append(
        "Read this file from the sandbox with a relative path such as "
        f"'inputs/{profile['filename']}'. Do not embed the data in the code."
    )
    return "\n".join(lines)


def prompt_notes(profiles: List[Dict[str, Any]]) -> str:
    """Joins several profile hints for injection into a prompt."""
    hints = [p.get("prompt_hint") for p in profiles if p.get("prompt_hint")]
    if not hints:
        return ""
    header = (
        "Uploaded input files (read-only, already present in the workspace). "
        "Load them from disk instead of inlining any data:"
    )
    return header + "\n\n" + "\n\n".join(hints)
