"""On-disk storage for uploaded files.

Storage layout: ``<UPLOAD_DIR>/<upload_id>/<safe_name>``. The directory name is
server-generated, so a hostile filename can never influence the path.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from pathlib import Path
from typing import Dict, Tuple

from app.core.config import settings
from app.uploads.validation import UploadValidationError, validate_upload_id

CHUNK_SIZE = 64 * 1024


def upload_root() -> Path:
    root = Path(settings.UPLOAD_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root


def new_upload_id() -> str:
    return uuid.uuid4().hex


def directory_for(upload_id: str) -> Path:
    return upload_root() / validate_upload_id(upload_id)


def relative_storage_path(upload_id: str, stored_name: str) -> str:
    """Path recorded in the database: relative to the upload root, never absolute."""
    validate_upload_id(upload_id)
    if not stored_name or "/" in stored_name or "\\" in stored_name or stored_name.startswith("."):
        raise UploadValidationError("Invalid stored filename.")
    return f"{upload_id}/{stored_name}"


def absolute_storage_path(relative_path: str) -> Path:
    """Resolves a stored path, guaranteeing it stays inside the upload root."""
    root = upload_root().resolve()
    candidate = (root / relative_path).resolve()
    if root != candidate.parent and root not in candidate.parents:
        raise UploadValidationError("Invalid storage path.")
    return candidate


async def write_stream(upload_file, destination: Path, limit_bytes: int) -> Tuple[int, str]:
    """Streams an ``UploadFile`` to disk, enforcing the size limit.

    Returns ``(size_bytes, sha256)``. The partial file is removed when the
    limit is exceeded or the client disconnects, so a hostile upload cannot
    leave junk behind.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    try:
        with open(destination, "wb") as handle:
            while True:
                chunk = await upload_file.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit_bytes:
                    raise UploadValidationError(
                        f"The file exceeds the {limit_bytes // (1024 * 1024)} MB limit."
                    )
                digest.update(chunk)
                handle.write(chunk)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return size, digest.hexdigest()


def copy_into_workspace(source: Path, workspace: Path, stored_name: str,
                        subdir: str = "inputs") -> str:
    """Copies an upload into the task workspace as a read-only input.

    Returns the workspace-relative POSIX path handed to generated code.
    """
    target_dir = workspace / subdir
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / stored_name
    if target.exists():
        target.chmod(0o644)
        target.unlink()
    shutil.copyfile(source, target)
    try:
        os.chmod(target, 0o444)  # read-only for the executing program
    except OSError:  # pragma: no cover - platform dependent
        pass
    return f"{subdir}/{stored_name}"


def delete_tree(relative_path: str) -> None:
    try:
        path = absolute_storage_path(relative_path)
    except UploadValidationError:
        return
    shutil.rmtree(path.parent, ignore_errors=True)


def public_metadata(record: Dict) -> Dict:
    """Strips anything that would reveal the server filesystem."""
    return {
        "upload_id": record.get("id"),
        "filename": record.get("original_filename"),
        "size_bytes": record.get("size_bytes"),
        "content_type": record.get("content_type"),
    }
