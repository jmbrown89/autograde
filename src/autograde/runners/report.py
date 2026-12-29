"""Aggregate per-student pipeline results into a cohort-wide CSV report."""

from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .student_report import report_data_path

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class StudentReportRow:
    student: str
    normalise_status: str = "-"
    validate_status: str = "-"
    steps: Dict[str, str] = field(default_factory=dict)
    steps_passed: int = 0
    steps_failed: int = 0
    diff_added: Optional[int] = None
    diff_modified: Optional[int] = None
    diff_removed: Optional[int] = None
    diff_changed: Optional[int] = None


@dataclass
class ReportSummary:
    submissions_dir: str
    output_file: str
    total_students: int
    step_names: List[str]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_json(path: Path) -> Optional[dict]:
    try:
        with open(report_data_path(path)) as fh:
            return json.load(fh)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def build_report(
    submissions_dir: Path,
    output_file: Optional[Path] = None,
) -> ReportSummary:
    """Walk submissions_dir and produce a cohort CSV report.

    Reads (where present):
    - normalise_summary.json  → per-student normalise status
    - code_diff_summary.json  → per-student diff file counts
    - <student>/validate_results.json → per-step pass/fail

    Writes one CSV row per student directory (hidden dirs excluded).
    """
    submissions_dir = Path(submissions_dir)

    # Index root-level summary files for fast O(1) lookup per student.
    normalise_index: Dict[str, str] = {}
    normalise_data = _load_json(submissions_dir / "normalise_summary.json")
    if normalise_data:
        for entry in normalise_data.get("results", []):
            normalise_index[entry["student"]] = entry.get("status", "-")

    diff_index: Dict[str, dict] = {}
    diff_data = _load_json(submissions_dir / "code_diff_summary.json")
    if diff_data:
        for entry in diff_data.get("results", []):
            diff_index[entry["student"]] = entry

    student_dirs = sorted(
        d
        for d in submissions_dir.iterdir()
        if d.is_dir() and not d.name.startswith(".")
    )

    rows: List[StudentReportRow] = []
    all_step_names: List[str] = []

    for student_dir in student_dirs:
        row = StudentReportRow(
            student=student_dir.name,
            normalise_status=normalise_index.get(student_dir.name, "-"),
        )

        diff_entry = diff_index.get(student_dir.name)
        if diff_entry and diff_entry.get("status") == "success":
            row.diff_added = diff_entry.get("added_files", 0)
            row.diff_modified = diff_entry.get("modified_files", 0)
            row.diff_removed = diff_entry.get("removed_files", 0)
            row.diff_changed = diff_entry.get("changed_files", 0)

        validate_data = _load_json(student_dir / "validate_results.json")
        if validate_data:
            row.validate_status = validate_data.get("status", "-")
            for step in validate_data.get("steps", []):
                name = step.get("name", "unknown")
                row.steps[name] = step.get("status", "-")
                if name not in all_step_names:
                    all_step_names.append(name)
            row.steps_passed = sum(
                1 for s in validate_data.get("steps", []) if s.get("status") == "pass"
            )
            row.steps_failed = sum(
                1 for s in validate_data.get("steps", []) if s.get("status") != "pass"
            )

        rows.append(row)

    if output_file is None:
        output_file = submissions_dir / "cohort_report.csv"
    output_file = Path(output_file)

    has_diff = any(r.diff_changed is not None for r in rows)

    fieldnames = ["student", "normalise_status", "validate_status"]
    for name in all_step_names:
        fieldnames.append(f"step:{name}")
    fieldnames += ["steps_passed", "steps_failed"]
    if has_diff:
        fieldnames += ["diff_added", "diff_modified", "diff_removed", "diff_changed"]

    with open(report_data_path(output_file), "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            record: dict = {
                "student": row.student,
                "normalise_status": row.normalise_status,
                "validate_status": row.validate_status,
                "steps_passed": row.steps_passed,
                "steps_failed": row.steps_failed,
            }
            for name in all_step_names:
                record[f"step:{name}"] = row.steps.get(name, "-")
            if has_diff:
                record["diff_added"] = (
                    row.diff_added if row.diff_added is not None else "-"
                )
                record["diff_modified"] = (
                    row.diff_modified if row.diff_modified is not None else "-"
                )
                record["diff_removed"] = (
                    row.diff_removed if row.diff_removed is not None else "-"
                )
                record["diff_changed"] = (
                    row.diff_changed if row.diff_changed is not None else "-"
                )
            writer.writerow(record)

    logger.info("Report written to %s (%d students)", output_file, len(rows))

    return ReportSummary(
        submissions_dir=str(submissions_dir),
        output_file=str(output_file),
        total_students=len(rows),
        step_names=list(all_step_names),
    )
