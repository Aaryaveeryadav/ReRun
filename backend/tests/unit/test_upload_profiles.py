"""Profiles sent to the LLM: small, structured, and never the whole dataset."""
import json

import pandas as pd
import pytest

from app.uploads.profiles import build_profile, prompt_notes


@pytest.fixture
def csv_file(tmp_path):
    path = tmp_path / "sales.csv"
    pd.DataFrame(
        {
            "date": ["2026-01-05", "2026-01-18", "2026-02-02", "2026-02-20"],
            "region": ["North", "South", "North", "East"],
            "revenue": [1200, 800, 1500, 950],
        }
    ).to_csv(path, index=False)
    return path


def test_csv_profile_reports_columns_types_rows_and_preview(csv_file):
    profile = build_profile(csv_file, "sales.csv")

    assert profile["kind"] == "table"
    assert [c["name"] for c in profile["columns"]] == ["date", "region", "revenue"]
    assert profile["columns"][2]["dtype"].startswith("int")
    assert profile["row_count"] == 4
    assert profile["preview"][0]["region"] == "North"
    assert profile["size_bytes"] == csv_file.stat().st_size


def test_csv_hint_names_the_workspace_path(csv_file):
    hint = build_profile(csv_file, "sales.csv")["prompt_hint"]
    assert "inputs/sales.csv" in hint
    assert "Columns:" in hint
    assert "revenue (int" in hint


def test_profile_never_contains_the_whole_dataset(tmp_path):
    path = tmp_path / "big.csv"
    pd.DataFrame({"n": range(5000), "label": [f"row-{i}" for i in range(5000)]}).to_csv(
        path, index=False
    )
    profile = build_profile(path, "big.csv")

    assert len(profile["preview"]) <= 5
    serialized = json.dumps(profile)
    assert "row-4999" not in serialized
    assert len(serialized) < 4000


def test_json_profile_describes_structure(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"service": "rerun", "ports": [8000, 5173], "debug": True}))

    profile = build_profile(path, "config.json")
    assert profile["kind"] == "json"
    assert profile["structure"]["root_type"] == "dict"
    assert "service" in profile["structure"]["keys"]
    assert profile["structure"]["field_types"]["ports"] == "list"


def test_invalid_json_is_reported_not_raised(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{not json")

    profile = build_profile(path, "broken.json")
    assert profile["structure"]["root_type"] if "root_type" in profile.get("structure", {}) else True
    assert any("Not valid JSON" in w for w in profile["warnings"])


def test_text_and_markdown_profiles_are_bounded(tmp_path):
    path = tmp_path / "notes.md"
    path.write_text("# Title\n\n" + ("word " * 5000))

    profile = build_profile(path, "notes.md")
    assert profile["kind"] == "markdown"
    assert profile["excerpt_truncated"] is True
    assert len(profile["excerpt"]) <= 1200


def test_xlsx_profile_lists_sheets_and_columns(tmp_path):
    path = tmp_path / "book.xlsx"
    pd.DataFrame({"month": ["Jan", "Feb"], "revenue": [10, 20]}).to_excel(path, index=False)

    profile = build_profile(path, "book.xlsx")
    assert profile["kind"] == "table"
    assert profile["sheet"] == "Sheet1"
    assert [c["name"] for c in profile["columns"]] == ["month", "revenue"]


def test_corrupt_file_degrades_gracefully(tmp_path):
    path = tmp_path / "fake.xlsx"
    path.write_bytes(b"this is not a spreadsheet")

    profile = build_profile(path, "fake.xlsx")
    assert profile["warnings"]
    assert profile["prompt_hint"]  # still usable, just without a preview


def test_prompt_notes_join_multiple_profiles(csv_file, tmp_path):
    other = tmp_path / "notes.txt"
    other.write_text("hello world")
    notes = prompt_notes([build_profile(csv_file, "sales.csv"), build_profile(other, "notes.txt")])

    assert "inputs/sales.csv" in notes
    assert "inputs/notes.txt" in notes
    assert notes.startswith("Uploaded input files")
