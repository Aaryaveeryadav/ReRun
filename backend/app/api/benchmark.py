"""Benchmark report API.

Serves the artifact produced by ``evaluation/runner.py`` so the dashboard shows
measured numbers instead of hard-coded marketing figures.
"""
import json
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, HTTPException

from app.core.config import settings

router = APIRouter(prefix="/benchmark", tags=["Benchmark"])


def _report_path() -> Path:
    return settings.BASE_DIR / "evaluation" / "benchmark_report.json"


@router.get("", response_model=Dict[str, Any])
async def get_benchmark_report() -> Dict[str, Any]:
    """Returns the latest benchmark run, or 404 when it has not been generated."""
    path = _report_path()
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail=(
                "No benchmark report found. Run "
                "`python evaluation/runner.py` to generate evaluation/benchmark_report.json."
            ),
        )
    try:
        with path.open("r", encoding="utf-8") as handle:
            report = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:  # pragma: no cover - corrupt file
        raise HTTPException(status_code=500, detail=f"Benchmark report unreadable: {exc}") from exc

    detailed = report.get("detailed_results", {})
    counts = {system: len(rows or []) for system, rows in detailed.items()}
    # Baseline runs use their own task ids, so counting unique ids would triple
    # the total. The benchmark size is the largest per-system run.
    report["task_count"] = max(counts.values()) if counts else 0
    report["tasks_per_system"] = counts
    report["source"] = "evaluation/benchmark_report.json"
    return report
