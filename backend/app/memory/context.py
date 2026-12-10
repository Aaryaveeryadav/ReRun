"""Task normalization and project-context compatibility for task memory.

Reuse is only allowed when the incoming task resolves to the *same normalized
task key* **and** the stored solution was produced for a compatible context.
A context encodes:

* project identity            -- ``settings.PROJECT_KEY``
* language / runtime          -- ``python`` + ``major.minor``
* dependencies                -- every package the stored solution imports must
                                 still be importable in this runtime
* task constraints            -- sandbox network policy and resource ceilings
* input files                 -- filename + content hash of every file the
                                 solution consumed

Everything here is deterministic and offline: no model, no network call.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.core.config import settings
from app.schemas.enums import NetworkPolicy

MEMORY_LANGUAGE = "python"

# Some distributions are imported under a different top-level module name.
_MODULE_ALIASES = {
    "opencv-python": "cv2",
    "opencv-python-headless": "cv2",
    "pillow": "PIL",
    "pyyaml": "yaml",
    "beautifulsoup4": "bs4",
    "scikit-learn": "sklearn",
    "python-dateutil": "dateutil",
    "python-multipart": "multipart",
}

_TRAILING_PUNCT = " \t\r\n.!?;:,"
_WHITESPACE = re.compile(r"\s+")

_import_probe_cache: Dict[str, bool] = {}


# --------------------------------------------------------------------------- task
def normalize_task(prompt: str) -> str:
    """Conservative normalization used for the exact match key.

    Deliberately limited to case folding, unicode normalization, whitespace
    collapsing and trailing punctuation: anything more aggressive would create
    collisions between genuinely different tasks.
    """
    if not prompt:
        return ""
    text = unicodedata.normalize("NFKC", prompt)
    text = text.casefold()
    text = _WHITESPACE.sub(" ", text).strip()
    return text.strip(_TRAILING_PUNCT)


def task_key(prompt: str) -> str:
    """Deterministic, indexable key for the normalized task."""
    return hashlib.sha256(normalize_task(prompt).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------ runtime
def runtime_version() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}"


def module_available(distribution: str) -> bool:
    """True when the top-level module for ``distribution`` can be imported."""
    if not distribution:
        return True
    name = distribution.strip()
    if not name:
        return True
    top_level = re.split(r"[<>=!~\[ ]", name, maxsplit=1)[0].strip()
    module = _MODULE_ALIASES.get(top_level.lower(), top_level.replace("-", "_"))
    if module in _import_probe_cache:
        return _import_probe_cache[module]
    try:
        import importlib.util

        available = importlib.util.find_spec(module) is not None
    except (ImportError, ValueError, AttributeError):
        available = False
    _import_probe_cache[module] = available
    return available


def current_constraints() -> Dict[str, Any]:
    """Sandbox policy fingerprint a solution was validated under."""
    policy = settings.NETWORK_POLICY
    return {
        "network_policy": policy.value if isinstance(policy, NetworkPolicy) else str(policy),
        "max_execution_time": int(settings.MAX_EXECUTION_TIME),
        "max_memory_mb": int(settings.MAX_MEMORY_MB),
        "max_cpu_cores": float(settings.MAX_CPU_CORES),
    }


def hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot_inputs(workspace: Optional[Path], filenames: Optional[Sequence[str]] = None) -> List[Dict[str, str]]:
    """Records ``[{filename, sha256}]`` for the files a solution consumed."""
    if workspace is None:
        return []
    workspace = Path(workspace)
    results: List[Dict[str, str]] = []
    if filenames:
        candidates = [workspace / name for name in filenames]
    else:
        candidates = [p for p in sorted(workspace.iterdir()) if p.is_file()] if workspace.exists() else []

    for path in candidates:
        if not path.is_file() or path.name.startswith(".") or path.suffix == ".py":
            continue
        try:
            results.append({"filename": path.name, "sha256": hash_file(path)})
        except OSError:  # pragma: no cover - unreadable input
            continue
    return sorted(results, key=lambda item: item["filename"])


# ----------------------------------------------------------------------- context
@dataclass(frozen=True)
class MemoryContext:
    """Everything that determines whether a stored solution still applies."""

    project_key: str = ""
    language: str = MEMORY_LANGUAGE
    runtime_version: str = ""
    dependencies: Tuple[str, ...] = ()
    constraints: Dict[str, Any] = field(default_factory=dict)
    input_files: Tuple[Dict[str, str], ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "project_key": self.project_key,
            "language": self.language,
            "runtime_version": self.runtime_version,
            "dependencies": list(self.dependencies),
            "constraints": dict(self.constraints),
            "input_files": [dict(item) for item in self.input_files],
        }

    def fingerprint(self) -> str:
        """Stable hash of the full context; used to deduplicate memory rows."""
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_memory_context(
    workspace: Optional[Path] = None,
    dependencies: Optional[Iterable[str]] = None,
    input_files: Optional[Sequence[str]] = None,
    constraints: Optional[Dict[str, Any]] = None,
) -> MemoryContext:
    """Builds the *current* context for an incoming task."""
    return MemoryContext(
        project_key=settings.PROJECT_KEY.strip(),
        language=MEMORY_LANGUAGE,
        runtime_version=runtime_version(),
        dependencies=tuple(sorted({d.strip() for d in (dependencies or []) if d and d.strip()})),
        constraints=dict(constraints or current_constraints()),
        input_files=tuple(snapshot_inputs(workspace, input_files)),
    )


def context_from_stored(
    project_key: str,
    language: str,
    runtime_version_value: str,
    dependencies: Optional[List[str]],
    constraints: Optional[Dict[str, Any]],
    input_files: Optional[List[Dict[str, str]]],
) -> MemoryContext:
    """Rebuilds a :class:`MemoryContext` from a persisted memory row."""
    return MemoryContext(
        project_key=project_key or "",
        language=language or "",
        runtime_version=runtime_version_value or "",
        dependencies=tuple(sorted(dependencies or [])),
        constraints=dict(constraints or {}),
        input_files=tuple(
            sorted((input_files or []), key=lambda item: item.get("filename", ""))
        ),
    )


# ----------------------------------------------------------------- compatibility
def check_context_compatibility(
    stored: MemoryContext,
    current: MemoryContext,
) -> Tuple[bool, List[str]]:
    """Deterministic compatibility gate. Returns ``(compatible, reasons)``.

    ``reasons`` always explains a rejection so the decision can be audited in the
    live event stream instead of silently skipping a candidate.
    """
    reasons: List[str] = []

    if (stored.project_key or "").strip().casefold() != (current.project_key or "").strip().casefold():
        reasons.append(
            f"project mismatch ('{stored.project_key}' != '{current.project_key}')"
        )

    if stored.language.casefold() != current.language.casefold():
        reasons.append(f"language mismatch ('{stored.language}' != '{current.language}')")

    if stored.runtime_version != current.runtime_version:
        reasons.append(
            f"runtime mismatch ('{stored.runtime_version}' != '{current.runtime_version}')"
        )

    missing = [dep for dep in stored.dependencies if not module_available(dep)]
    if missing:
        reasons.append(f"dependencies unavailable in current runtime: {', '.join(sorted(missing))}")

    stored_constraints = stored.constraints or {}
    current_constraints_map = current.constraints or {}

    stored_policy = str(stored_constraints.get("network_policy", "DISABLED"))
    current_policy = str(current_constraints_map.get("network_policy", "DISABLED"))
    if stored_policy != current_policy:
        reasons.append(
            f"network policy mismatch ('{stored_policy}' != '{current_policy}')"
        )

    for key, label in (
        ("max_execution_time", "execution time limit"),
        ("max_memory_mb", "memory limit"),
        ("max_cpu_cores", "CPU limit"),
    ):
        stored_value = stored_constraints.get(key)
        current_value = current_constraints_map.get(key)
        if stored_value is None or current_value is None:
            continue
        try:
            if float(current_value) < float(stored_value):
                reasons.append(
                    f"{label} is stricter now ({current_value} < {stored_value})"
                )
        except (TypeError, ValueError):  # pragma: no cover - defensive
            reasons.append(f"{label} could not be compared")

    stored_inputs = sorted((dict(i) for i in stored.input_files), key=lambda i: i.get("filename", ""))
    current_inputs = sorted((dict(i) for i in current.input_files), key=lambda i: i.get("filename", ""))
    if stored_inputs != current_inputs:
        reasons.append(
            "input files differ "
            f"(stored={[i.get('filename') for i in stored_inputs]}, "
            f"current={[i.get('filename') for i in current_inputs]})"
        )

    return (len(reasons) == 0, reasons)
