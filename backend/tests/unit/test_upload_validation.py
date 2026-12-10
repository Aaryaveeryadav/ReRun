"""Upload validation: names, types and size limits.

Uploads are untrusted, so every rule here guards the path from the browser into
the workspace.
"""

import pytest

from app.core.config import settings
from app.uploads.validation import (
    UploadValidationError,
    allowed_extensions,
    sanitize_filename,
    validate_upload,
    validate_upload_id,
)


def test_allowed_extensions_come_from_configuration(monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_UPLOAD_EXTENSIONS", "csv, .JSON , md")
    assert allowed_extensions() == (".csv", ".json", ".md")


def test_path_traversal_is_stripped():
    assert sanitize_filename("../../etc/passwd.csv") == "passwd.csv"
    assert sanitize_filename("..\\..\\windows\\data.json") == "data.json"
    # A bare traversal segment has no usable name at all.
    with pytest.raises(UploadValidationError):
        sanitize_filename("../../")
    with pytest.raises(UploadValidationError):
        sanitize_filename("..")


def test_absolute_paths_are_reduced_to_a_basename():
    assert sanitize_filename("/etc/cron.d/notes.txt") == "notes.txt"
    assert sanitize_filename("C:\\Users\\me\\sales.csv") == "sales.csv"


def test_hidden_files_and_control_characters_are_rejected():
    with pytest.raises(UploadValidationError):
        sanitize_filename(".env")
    with pytest.raises(UploadValidationError):
        sanitize_filename("bad\x00name.csv")
    with pytest.raises(UploadValidationError):
        sanitize_filename("tab\tname.csv")


def test_unsupported_extensions_are_rejected_with_a_helpful_message():
    with pytest.raises(UploadValidationError) as excinfo:
        sanitize_filename("payload.exe")
    message = str(excinfo.value)
    assert ".exe" in message
    assert ".csv" in message  # tells the caller what is allowed


def test_missing_filename_or_extension_is_rejected():
    with pytest.raises(UploadValidationError):
        sanitize_filename("")
    with pytest.raises(UploadValidationError):
        sanitize_filename("README")


def test_unsafe_characters_are_normalised():
    assert sanitize_filename("My Sales (2026)!!.CSV") == "My_Sales_2026.csv"
    assert sanitize_filename("naïve data.csv") == "na_ve_data.csv"
    # Long names are truncated but keep their extension.
    long_name = sanitize_filename("x" * 200 + ".csv")
    assert len(long_name) <= 65 and long_name.endswith(".csv")


def test_size_limits_are_enforced(monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_BYTES", 1024)
    assert validate_upload("ok.csv", 1024)[0] == "ok.csv"
    with pytest.raises(UploadValidationError) as excinfo:
        validate_upload("big.csv", 2048)
    assert "exceeds" in str(excinfo.value)

    with pytest.raises(UploadValidationError):
        validate_upload("empty.csv", 0)


def test_content_types_are_derived_from_the_validated_extension():
    assert validate_upload("a.csv", 10)[1] == "text/csv"
    assert validate_upload("a.json", 10)[1] == "application/json"
    assert validate_upload("a.xlsx", 10)[1].startswith("application/vnd.openxml")


@pytest.mark.parametrize("bad", ["", "nothex", "../etc", "0" * 31, "A" * 32])
def test_upload_ids_must_be_server_generated_hex(bad):
    with pytest.raises(UploadValidationError):
        validate_upload_id(bad)


def test_valid_upload_id_is_accepted():
    assert validate_upload_id("a" * 32) == "a" * 32


def test_storage_paths_stay_inside_the_upload_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path)
    from app.uploads.storage import absolute_storage_path

    inside = absolute_storage_path(f"{'b' * 32}/file.csv")
    assert str(inside).startswith(str(tmp_path))

    with pytest.raises(UploadValidationError):
        absolute_storage_path(f"{'b' * 32}/../../escape.csv")
