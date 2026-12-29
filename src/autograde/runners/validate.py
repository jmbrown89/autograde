"""Run configurable validation steps against normalised submissions."""

from __future__ import annotations

import json
import logging
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from difflib import unified_diff
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ImportError:
        tomllib = None  # type: ignore[assignment]

from tqdm import tqdm

from .student_report import report_data_path, write_student_pipeline_report

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass
class ValidationStepConfig:
    name: str
    type: str  # "command" or "diff"
    run: str
    expected: Optional[str] = None  # diff type: path to expected output file
    timeout: int = 60
    working_dir: Optional[str] = None  # overrides top-level working_dir


@dataclass
class ValidationConfig:
    steps: List[ValidationStepConfig]
    working_dir: Optional[str] = None  # relative to each student's code dir


def _parse_steps(raw_steps: List[Dict[str, Any]]) -> List[ValidationStepConfig]:
    return [
        ValidationStepConfig(
            name=s["name"],
            type=s.get("type", "command"),
            run=s["run"],
            expected=s.get("expected"),
            timeout=int(s.get("timeout", 60)),
            working_dir=s.get("working_dir"),
        )
        for s in raw_steps
    ]


def load_config(path: Path) -> ValidationConfig:
    """Load a validation config from a TOML or JSON file."""
    suffix = path.suffix.lower()

    if suffix == ".toml":
        if tomllib is None:
            raise RuntimeError(
                "TOML config requires the 'tomli' package on Python < 3.11. "
                "Run: pip install tomli"
            )
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    else:
        with open(path) as fh:
            data = json.load(fh)

    return ValidationConfig(
        steps=_parse_steps(data.get("steps", [])),
        working_dir=data.get("working_dir"),
    )


def load_config_dict(data: Dict[str, Any]) -> ValidationConfig:
    """Load a validation config from an already-parsed dict."""
    return ValidationConfig(
        steps=_parse_steps(data.get("steps", [])),
        working_dir=data.get("working_dir"),
    )


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass
class StepResult:
    name: str
    type: str
    status: str  # "pass" | "fail" | "error" | "timeout"
    exit_code: Optional[int]
    stdout: str
    stderr: str
    duration_s: float
    diff: Optional[str] = None  # unified diff string for "diff" steps


@dataclass
class StudentValidationResult:
    student: str
    validated_at: str
    status: str  # "pass" | "fail" | "error"
    steps: List[StepResult] = field(default_factory=list)


@dataclass
class ValidationSummaryEntry:
    student: str
    status: str
    steps_passed: int
    steps_failed: int


@dataclass
class ValidationSummary:
    submissions_dir: str
    config_file: str
    total_students: int
    passed_students: int
    failed_students: int
    errored_students: int
    skipped_students: int
    results: List[ValidationSummaryEntry]


# ---------------------------------------------------------------------------
# Step execution
# ---------------------------------------------------------------------------


def _resolve_expected(
    expected: str, config_dir: Path, student_code_dir: Path
) -> Optional[Path]:
    """Resolve an expected-output file path, checking config dir then student dir."""
    for base in (config_dir, student_code_dir):
        candidate = base / expected
        if candidate.exists():
            return candidate
    return None


def _run_step(step: ValidationStepConfig, cwd: Path, config_dir: Path) -> StepResult:
    """Execute one validation step and return the result."""
    run_dir = cwd / step.working_dir if step.working_dir else cwd

    stdout = ""
    stderr = ""
    exit_code: Optional[int] = None
    status = "pass"
    diff_output: Optional[str] = None
    start = time.monotonic()

    try:
        proc = subprocess.run(
            step.run,
            shell=True,  # noqa: S602 — commands come from user-authored config
            cwd=run_dir,
            capture_output=True,
            text=True,
            timeout=step.timeout,
        )
        duration = time.monotonic() - start
        stdout = proc.stdout
        stderr = proc.stderr
        exit_code = proc.returncode

        if step.type == "diff":
            if not step.expected:
                status = "error"
                stderr = (
                    stderr + "\nNo 'expected' file specified for diff step."
                ).lstrip()
            else:
                expected_path = _resolve_expected(step.expected, config_dir, run_dir)
                if expected_path is None:
                    status = "error"
                    stderr = (
                        stderr + f"\nExpected output file not found: {step.expected}"
                    ).lstrip()
                else:
                    expected_lines = expected_path.read_text().splitlines(keepends=True)
                    actual_lines = stdout.splitlines(keepends=True)
                    diff_lines = list(
                        unified_diff(
                            expected_lines,
                            actual_lines,
                            fromfile="expected",
                            tofile="actual",
                        )
                    )
                    if diff_lines:
                        diff_output = "".join(diff_lines)
                        status = "fail"
                    else:
                        status = "pass"
        else:
            status = "pass" if exit_code == 0 else "fail"

    except subprocess.TimeoutExpired as exc:
        duration = time.monotonic() - start
        stdout = exc.stdout or ""
        stderr = (
            (exc.stderr or "") + f"\nStep timed out after {step.timeout}s"
        ).lstrip()
        status = "timeout"

    except Exception as exc:
        duration = time.monotonic() - start
        stderr = str(exc)
        status = "error"

    return StepResult(
        name=step.name,
        type=step.type,
        status=status,
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        duration_s=round(duration, 3),
        diff=diff_output,
    )


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------


class SubmissionValidator:
    """Run validation steps against normalised student submissions."""

    def __init__(self, config: ValidationConfig, config_path: Path) -> None:
        self.config = config
        self.config_path = config_path
        self.config_dir = config_path.parent

    def validate_student(self, student_dir: Path) -> StudentValidationResult:
        """Run all validation steps for one student and write results JSON."""
        code_dir = student_dir / "code"
        if not code_dir.exists():
            code_dir = student_dir

        cwd = (
            code_dir / self.config.working_dir if self.config.working_dir else code_dir
        )

        step_results: List[StepResult] = []
        overall_status = "pass"

        for step in self.config.steps:
            result = _run_step(step, cwd, self.config_dir)
            step_results.append(result)
            if result.status in ("fail", "error", "timeout"):
                overall_status = "fail"

        student_result = StudentValidationResult(
            student=student_dir.name,
            validated_at=datetime.now(timezone.utc).isoformat(),
            status=overall_status,
            steps=step_results,
        )

        results_file = report_data_path(student_dir / "validate_results.json")
        with open(results_file, "w") as fh:
            json.dump(asdict(student_result), fh, indent=2)

        write_student_pipeline_report(student_dir)
        return student_result

    def validate(
        self,
        submissions_dir: Path,
        force: bool = False,
        only_students: Optional[Set[str]] = None,
        limit: Optional[int] = None,
    ) -> ValidationSummary:
        """Run validation for all (or selected) students in a submissions directory."""
        student_dirs = sorted(
            d
            for d in submissions_dir.iterdir()
            if d.is_dir() and not d.name.startswith(".")
        )

        if only_students is not None:
            student_dirs = [d for d in student_dirs if d.name in only_students]

        if limit is not None:
            student_dirs = student_dirs[:limit]

        summary_entries: List[ValidationSummaryEntry] = []
        passed = failed = errored = skipped = 0

        for student_dir in tqdm(student_dirs, desc="Validating", unit="student"):
            results_file = report_data_path(student_dir / "validate_results.json")

            if results_file.exists() and not force:
                logger.info(
                    "Skipping %s (results exist, use --force to rerun)",
                    student_dir.name,
                )
                skipped += 1
                try:
                    with open(results_file) as fh:
                        existing = json.load(fh)
                    steps_passed = sum(
                        1
                        for s in existing.get("steps", [])
                        if s.get("status") == "pass"
                    )
                    steps_failed = sum(
                        1
                        for s in existing.get("steps", [])
                        if s.get("status") != "pass"
                    )
                    summary_entries.append(
                        ValidationSummaryEntry(
                            student=student_dir.name,
                            status=existing.get("status", "unknown"),
                            steps_passed=steps_passed,
                            steps_failed=steps_failed,
                        )
                    )
                    write_student_pipeline_report(student_dir)
                except Exception:
                    pass
                continue

            try:
                result = self.validate_student(student_dir)
                steps_passed = sum(1 for s in result.steps if s.status == "pass")
                steps_failed = sum(1 for s in result.steps if s.status != "pass")
                summary_entries.append(
                    ValidationSummaryEntry(
                        student=result.student,
                        status=result.status,
                        steps_passed=steps_passed,
                        steps_failed=steps_failed,
                    )
                )
                if result.status == "pass":
                    passed += 1
                else:
                    failed += 1
            except Exception as exc:
                logger.error("Error validating %s: %s", student_dir.name, exc)
                errored += 1
                summary_entries.append(
                    ValidationSummaryEntry(
                        student=student_dir.name,
                        status="error",
                        steps_passed=0,
                        steps_failed=len(self.config.steps),
                    )
                )

        summary = ValidationSummary(
            submissions_dir=str(submissions_dir),
            config_file=str(self.config_path),
            total_students=len(summary_entries),
            passed_students=passed,
            failed_students=failed,
            errored_students=errored,
            skipped_students=skipped,
            results=summary_entries,
        )

        summary_file = submissions_dir / "validate_summary.json"
        with open(report_data_path(summary_file), "w") as fh:
            json.dump(asdict(summary), fh, indent=2)

        return summary


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def validate_submissions(
    submissions_dir: str,
    config_file: str,
    force: bool = False,
    only_students: Optional[Set[str]] = None,
    limit: Optional[int] = None,
) -> ValidationSummary:
    """Validate normalised submissions using the given config file."""
    submissions_path = Path(submissions_dir)
    config_path = Path(config_file)

    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")
    if not submissions_path.is_dir():
        raise FileNotFoundError(f"Submissions directory not found: {submissions_path}")

    config = load_config(config_path)
    validator = SubmissionValidator(config=config, config_path=config_path)
    return validator.validate(
        submissions_path,
        force=force,
        only_students=only_students,
        limit=limit,
    )


def validate_submissions_from_data(
    submissions_dir: str,
    config_data: Dict[str, Any],
    config_label: str = "<inline-config>",
    force: bool = False,
    only_students: Optional[Set[str]] = None,
    limit: Optional[int] = None,
) -> ValidationSummary:
    """Validate normalised submissions using config data supplied in memory."""
    submissions_path = Path(submissions_dir)

    if not submissions_path.is_dir():
        raise FileNotFoundError(f"Submissions directory not found: {submissions_path}")

    config = load_config_dict(config_data)
    validator = SubmissionValidator(config=config, config_path=Path(config_label))
    return validator.validate(
        submissions_path,
        force=force,
        only_students=only_students,
        limit=limit,
    )
