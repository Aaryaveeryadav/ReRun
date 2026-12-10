"""Validation must judge the result, never the exit code."""
import pytest

from app.agents.master.context import ExecutionRecord, TaskContext
from app.agents.validator.agent import TaskValidationAgent
from app.agents.validator.rules import SemanticValidationRules


def test_prompt_named_outputs_are_required():
    expected = SemanticValidationRules.expected_files_from_prompt(
        "Analyze sales.csv, calculate monthly revenue, and generate sales_chart.png"
    )
    assert expected == ["sales_chart.png"]  # sales.csv is the input, not an output


def test_output_verbs_are_required_for_a_file_to_count():
    assert SemanticValidationRules.expected_files_from_prompt("what is in data.csv?") == []
    assert SemanticValidationRules.expected_files_from_prompt("save a copy as report.md") == [
        "report.md"
    ]


def test_declared_inputs_are_never_expected_back():
    expected = SemanticValidationRules.expected_files_from_prompt(
        "generate a chart from inputs/sales.csv", input_files=["inputs/sales.csv"]
    )
    assert "sales.csv" not in expected


def test_minimum_size_depends_on_the_file_type():
    assert SemanticValidationRules.minimum_size("chart.png") >= 200
    assert SemanticValidationRules.minimum_size("summary.csv") <= 10


def test_small_csv_is_a_valid_deliverable():
    checks, failures = SemanticValidationRules.check_file_deliverables(
        [{"name": "summary.csv", "required": True}],
        [{"filename": "summary.csv", "file_size_bytes": 107}],
    )
    assert failures == []
    assert checks[0]["passed"] is True


def test_empty_image_is_rejected(tmp_path):
    fake = tmp_path / "chart.png"
    fake.write_text("not really a png" * 20)
    checks, failures = SemanticValidationRules.check_file_deliverables(
        [{"name": "chart.png", "required": True}],
        [{"filename": "chart.png", "file_size_bytes": fake.stat().st_size,
          "storage_path": str(fake)}],
    )
    assert failures and "not a valid png" in failures[0]


def test_missing_deliverable_is_a_failure():
    _, failures = SemanticValidationRules.check_file_deliverables(
        [{"name": "report.md", "required": True}], []
    )
    assert any("was not produced" in failure for failure in failures)


@pytest.mark.asyncio
async def test_task_passing_only_because_it_did_not_use_the_inputs(tmp_path):
    """Exit 0 + a chart, but the upload was ignored: false success."""
    context = TaskContext(
        task_id="false-success",
        prompt="Analyze sales.csv and generate sales_chart.png",
        files_available=["inputs/sales.csv"],
    )
    context.add_code_version(
        source_code="print('chart from invented numbers')",
        entrypoint="main.py",
        dependencies=["matplotlib"],
        agent="coding_agent",
        modification_reason="Initial generation from plan",
    )
    context.record_execution(
        ExecutionRecord(
            attempt=1, exit_code=0, stdout="rows: 6", stderr="", duration_ms=10.0,
            cpu_usage_pct=1.0, memory_usage_mb=10.0, artifacts=[],
        )
    )
    chart = tmp_path / "sales_chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 600)
    context.artifacts.append(
        {"filename": "sales_chart.png", "file_size_bytes": chart.stat().st_size,
         "storage_path": str(chart), "file_type": "image/png"}
    )

    result = await TaskValidationAgent().validate_task(context)

    assert result.passed is False
    assert any("does not reference" in failure for failure in result.failures)
    assert result.is_false_success is True


@pytest.mark.asyncio
async def test_task_that_uses_the_upload_passes(tmp_path):
    context = TaskContext(
        task_id="genuine",
        prompt="Analyze sales.csv and generate sales_chart.png",
        files_available=["inputs/sales.csv"],
    )
    context.add_code_version(
        source_code="import pandas as pd\npd.read_csv('inputs/sales.csv')",
        entrypoint="main.py",
        dependencies=["pandas"],
        agent="coding_agent",
        modification_reason="Initial generation from plan",
    )
    context.record_execution(
        ExecutionRecord(
            attempt=1, exit_code=0, stdout="revenue 5450", stderr="", duration_ms=10.0,
            cpu_usage_pct=1.0, memory_usage_mb=10.0, artifacts=[],
        )
    )
    chart = tmp_path / "sales_chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 600)
    context.artifacts.append(
        {"filename": "sales_chart.png", "file_size_bytes": chart.stat().st_size,
         "storage_path": str(chart), "file_type": "image/png"}
    )

    result = await TaskValidationAgent().validate_task(context)
    assert result.passed is True, result.failures
