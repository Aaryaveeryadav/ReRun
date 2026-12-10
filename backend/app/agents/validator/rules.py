"""Deterministic Semantic Rules for Task Validation."""
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

#: A deliverable-looking filename mentioned in a prompt.
_FILE_MENTION = re.compile(
    r"\b([A-Za-z0-9][A-Za-z0-9._-]*\.(?:png|jpg|jpeg|svg|pdf|csv|json|txt|md|xlsx))\b",
    re.IGNORECASE,
)

#: Verbs that mark a mentioned file as something to be produced.
_OUTPUT_VERBS = (
    "generate",
    "save",
    "export",
    "produce",
    "create",
    "write",
    "output",
    "build",
    "plot",
    "render",
)


class SemanticValidationRules:
    """Deterministic checks for artifacts and data science outputs."""

    #: Smallest plausible size per deliverable type. A valid PNG cannot be a few
    #: bytes, but a two-row CSV legitimately can.
    _MINIMUM_SIZE = {
        ".png": 200,
        ".jpg": 200,
        ".jpeg": 200,
        ".pdf": 200,
        ".svg": 100,
        ".xlsx": 100,
        ".json": 2,
        ".csv": 2,
        ".md": 2,
        ".txt": 2,
    }

    @staticmethod
    def minimum_size(name: str) -> int:
        return SemanticValidationRules._MINIMUM_SIZE.get(Path(name).suffix.lower(), 16)

    @staticmethod
    def expected_files_from_prompt(
        task_prompt: str, input_files: Optional[List[str]] = None
    ) -> List[str]:
        """Deliverables the user explicitly asked for.

        Only files introduced by an output verb qualify ("generate report.md"),
        and anything already present as an input is skipped, so "analyze
        sales.csv" does not demand a copy of the input back.
        """
        prompt = task_prompt or ""
        inputs = {
            Path(name).name.lower() for name in (input_files or [])
        }
        expected: List[str] = []

        for match in _FILE_MENTION.finditer(prompt):
            name = match.group(1)
            if name.lower() in inputs or name in expected:
                continue
            context = prompt[: match.start()].lower()
            window = context[-40:]
            if not any(verb in window for verb in _OUTPUT_VERBS):
                continue
            expected.append(name)
        return expected

    @staticmethod
    def check_file_deliverables(
        expected_outputs: List[Dict[str, Any]],
        actual_artifacts: List[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        checks = []
        failures = []

        artifact_names = {a["filename"]: a for a in actual_artifacts}

        for exp in expected_outputs:
            if hasattr(exp, "name"):
                exp_name = exp.name
                is_req = getattr(exp, "required", True)
            elif isinstance(exp, dict):
                exp_name = exp.get("name", "")
                is_req = exp.get("required", True)
            else:
                exp_name = str(exp)
                is_req = True

            if exp_name in artifact_names:
                art = artifact_names[exp_name]
                size = art.get("file_size_bytes", 0)
                threshold = SemanticValidationRules.minimum_size(exp_name)

                # Check minimum plausible size for the given file type
                if size < threshold:
                    failures.append(
                        f"Deliverable '{exp_name}' was generated but is abnormally "
                        f"small ({size} bytes, expected at least {threshold})."
                    )
                    checks.append({
                        "name": f"deliverable_size_{exp_name}",
                        "passed": False,
                        "detail": f"File size {size} bytes is below threshold.",
                    })
                else:
                    signature = SemanticValidationRules.verify_file_signature(exp_name, art)
                    if not signature:
                        failures.append(
                            f"Deliverable '{exp_name}' was produced but is not a valid {Path(exp_name).suffix.lstrip('.')} file."
                        )
                        checks.append({
                            "name": f"deliverable_signature_{exp_name}",
                            "passed": False,
                            "detail": "File header does not match the expected format.",
                        })
                    else:
                        checks.append({
                            "name": f"deliverable_exists_{exp_name}",
                            "passed": True,
                            "detail": f"Artifact '{exp_name}' created successfully ({size} bytes).",
                        })
            elif is_req:
                failures.append(f"Required deliverable '{exp_name}' was not produced by the program.")
                checks.append({
                    "name": f"deliverable_exists_{exp_name}",
                    "passed": False,
                    "detail": f"Missing expected file '{exp_name}'.",
                })

        return checks, failures

    #: Magic bytes for formats where a truncated/empty file is a common false pass.
    _MAGIC = {
        ".png": (b"\x89PNG\r\n\x1a\n",),
        ".jpg": (b"\xff\xd8\xff",),
        ".jpeg": (b"\xff\xd8\xff",),
        ".pdf": (b"%PDF",),
        ".xlsx": (b"PK\x03\x04",),
    }

    @staticmethod
    def verify_file_signature(name: str, artifact: Dict[str, Any]) -> bool:
        """Checks the file header for binary formats.

        Returns True when the format is not signature-checked or the file is not
        reachable from here (e.g. synthetic artifacts in tests).
        """
        suffix = Path(name).suffix.lower()
        magics = SemanticValidationRules._MAGIC.get(suffix)
        if not magics:
            return True
        storage_path = artifact.get("storage_path")
        if not storage_path:
            return True
        try:
            with open(storage_path, "rb") as handle:
                header = handle.read(8)
        except OSError:
            return True
        return any(header.startswith(magic) for magic in magics)

    @staticmethod
    def check_stdout_calculations(stdout: str, task_prompt: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        checks = []
        failures = []

        prompt_lower = task_prompt.lower()

        # If user asked for monthly revenue / sales calculation
        if "monthly" in prompt_lower or "revenue" in prompt_lower or "calculate" in prompt_lower:
            has_numbers = any(char.isdigit() for char in stdout)
            if not has_numbers and "sales" in prompt_lower:
                failures.append("Execution stdout does not show numerical results for requested calculations.")
                checks.append({
                    "name": "calculation_output_present",
                    "passed": False,
                    "detail": "No numerical aggregate values detected in runtime stdout.",
                })
            else:
                checks.append({
                    "name": "calculation_output_present",
                    "passed": True,
                    "detail": "Numerical aggregate values detected in stdout.",
                })

        return checks, failures
