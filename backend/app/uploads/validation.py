"""Validation rules for user-supplied data files.

Uploads are untrusted input. Nothing derived from the client's filename is ever
used as a filesystem path: the name is reduced to a basename, stripped to a safe
character set, and only then joined under a server-generated directory.
"""
from __future__ import annotations

import re

from app.core.config import settings

#: Canonical content type per accepted extension.
CONTENT_TYPES = {
    ".csv": "text/csv",
    ".json": "application/json",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

#: Every accepted extension, in the order shown to users.
DEFAULT_EXTENSIONS = (".csv", ".json", ".txt", ".md", ".markdown", ".xlsx")

_UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_STEM_LENGTH = 60


class UploadValidationError(ValueError):
    """Rejected upload. The message is safe to surface to the browser."""


def allowed_extensions() -> tuple[str, ...]:
    """Extensions permitted by configuration (comma separated in the env)."""
    configured = getattr(settings, "ALLOWED_UPLOAD_EXTENSIONS", "") or ""
    if isinstance(configured, str):
        candidates = [part.strip().lower() for part in configured.split(",") if part.strip()]
    else:  # pragma: no cover - defensive for list-style overrides
        candidates = [str(part).strip().lower() for part in configured]
    extensions = tuple(item if item.startswith(".") else f".{item}" for item in candidates)
    return extensions or DEFAULT_EXTENSIONS


def max_size_bytes() -> int:
    return int(settings.MAX_UPLOAD_SIZE_BYTES)


def validate_upload_id(upload_id: str) -> str:
    """Upload ids are server-generated hex strings; anything else is rejected."""
    if not isinstance(upload_id, str) or not _UPLOAD_ID_RE.match(upload_id):
        raise UploadValidationError("Unknown upload reference.")
    return upload_id


def sanitize_filename(raw_name: str) -> str:
    """Returns a filesystem-safe basename for a client-supplied filename.

    Handles POSIX and Windows separators, escaping ``..`` components, control
    characters and empty/absurd names.
    """
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise UploadValidationError("A filename is required.")

    # Both separators are stripped explicitly: Path() on POSIX treats "a\\b" as
    # one component, which would let a Windows-style path through on a POSIX host.
    candidate = raw_name.replace("\\", "/").split("/")[-1].strip()
    if candidate in ("", ".", ".."):
        raise UploadValidationError("A filename is required.")
    if "\x00" in candidate or any(ord(ch) < 32 for ch in candidate):
        raise UploadValidationError("The filename contains control characters.")

    if candidate.startswith("."):
        # ".env", ".bashrc": hidden file masquerading as data.
        raise UploadValidationError("Filenames may not start with a dot.")

    suffix = ""
    stem = candidate
    if "." in candidate:
        stem, _, extension = candidate.rpartition(".")
        suffix = f".{extension.lower()}"
        if suffix not in allowed_extensions():
            raise UploadValidationError(
                "Unsupported file type '"
                f"{suffix}'. Allowed types: {', '.join(allowed_extensions())}."
            )
    else:
        raise UploadValidationError(
            "The file has no extension. Allowed types: "
            f"{', '.join(allowed_extensions())}."
        )

    safe_stem = _UNSAFE_CHARS.sub("_", stem).strip("._-")[:_MAX_STEM_LENGTH]
    if not safe_stem:
        safe_stem = "upload"
    return f"{safe_stem}{suffix}"


def validate_upload(raw_name: str, size_bytes: int) -> tuple[str, str]:
    """Validates a candidate upload, returning ``(safe_name, content_type)``."""
    safe_name = sanitize_filename(raw_name)

    if size_bytes <= 0:
        raise UploadValidationError("The uploaded file is empty.")
    limit = max_size_bytes()
    if size_bytes > limit:
        raise UploadValidationError(
            f"The file is {_human(size_bytes)}, which exceeds the {_human(limit)} limit."
        )

    suffix = "." + safe_name.rpartition(".")[2].lower()
    return safe_name, CONTENT_TYPES.get(suffix, "application/octet-stream")


def _human(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{num_bytes} B"
