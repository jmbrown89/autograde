"""Build per-student pipeline markdown reports."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree as ET

REPORT_MARKDOWN_NAME = "submission_report.md"
REPORT_PDF_NAME = "submission_report.pdf"


def _windows_room(path: Path) -> int:
    # MAX_PATH includes the terminating NUL. Count UTF-16 units, not code points.
    return 259 - len(os.path.abspath(path).encode("utf-16-le", "surrogatepass")) // 2


def student_report_path(student_dir: Path) -> Path:
    """Pick one stem for both formats, allowing for the longer PDF extension."""
    if sys.platform != "win32" or _windows_room(student_dir / REPORT_PDF_NAME) >= 0:
        return student_dir / REPORT_MARKDOWN_NAME
    if _windows_room(student_dir / "ag-rpt.pdf") >= 0:
        return student_dir / "ag-rpt.md"

    # The student directory itself is too long. Use the full name (including
    # the student ID) to distinguish reports alongside code_diff_summary.json.
    room = _windows_room(student_dir.parent / "r-.pdf")
    if room < 10:
        # Don't truncate the identifier further. Use native extended paths
        # and let the PDF renderer work in a short temporary directory.
        return report_data_path(student_dir / REPORT_MARKDOWN_NAME)
    key = hashlib.blake2b(student_dir.name.encode("utf-8"), digest_size=8).hexdigest()
    return student_dir.parent / f"r-{key[:room]}.md"


def report_data_path(path: Path) -> Path:
    """Keep internal files at their original location beyond MAX_PATH."""
    if os.name != "nt" or _windows_room(path) >= 0:
        return path
    absolute = os.path.abspath(path)
    if absolute.startswith("\\\\?\\"):
        return path
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def _load_json(path: Path) -> Optional[dict]:
    try:
        with open(report_data_path(path), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _index_summary(path: Path) -> Dict[str, dict]:
    data = _load_json(path)
    if not data:
        return {}
    return {
        entry["student"]: entry
        for entry in data.get("results", [])
        if isinstance(entry, dict) and "student" in entry
    }


def _format_duration_seconds(value: Any) -> str:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return "-"
    return f"{seconds:.3f}s"


def _parse_trx_duration(raw: str) -> Optional[float]:
    if not raw:
        return None
    try:
        hours, minutes, seconds = raw.split(":")
        return (int(hours) * 3600) + (int(minutes) * 60) + float(seconds)
    except Exception:
        return None


def _summarise_trx_file(path: Path) -> dict:
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {
            "path": str(path),
            "status": "error",
            "error": str(exc),
            "runs": [],
        }

    ns = {"trx": "http://microsoft.com/schemas/VisualStudio/TeamTest/2010"}
    counters = root.find("./trx:ResultSummary/trx:Counters", ns)
    if counters is None:
        counters = root.find("./ResultSummary/Counters")
    stdout = root.findtext(
        "./trx:ResultSummary/trx:Output/trx:StdOut", default="", namespaces=ns
    ) or root.findtext("./ResultSummary/Output/StdOut", default="")

    results: List[dict] = []
    for node in root.findall("./trx:Results/trx:UnitTestResult", ns) or root.findall(
        "./Results/UnitTestResult"
    ):
        duration_s = _parse_trx_duration(node.attrib.get("duration", ""))
        outcome = node.attrib.get("outcome", "Unknown")
        results.append(
            {
                "name": node.attrib.get("testName", "<unknown>"),
                "outcome": outcome,
                "duration_s": duration_s,
                "error_message": (
                    node.findtext(
                        "./trx:Output/trx:ErrorInfo/trx:Message",
                        default="",
                        namespaces=ns,
                    )
                    or node.findtext("./Output/ErrorInfo/Message", default="")
                ),
                "stack_trace": (
                    node.findtext(
                        "./trx:Output/trx:ErrorInfo/trx:StackTrace",
                        default="",
                        namespaces=ns,
                    )
                    or node.findtext("./Output/ErrorInfo/StackTrace", default="")
                ),
            }
        )

    failed = [result for result in results if result["outcome"].lower() != "passed"]
    return {
        "path": str(path),
        "status": "success",
        "counters": counters.attrib if counters is not None else {},
        "stdout": stdout.strip(),
        "results": results,
        "failed": failed,
    }


def _collect_trx_runs(student_dir: Path) -> List[dict]:
    code_dir = student_dir / "code"
    if not code_dir.is_dir():
        return []
    trx_files = sorted(code_dir.rglob("*.trx"))
    return [_summarise_trx_file(path) for path in trx_files]


def _status_icon(status: Optional[str]) -> str:
    if status is None:
        return "-"
    value = str(status).lower()
    if value in {
        "success",
        "pass",
        "passed",
        "processed",
        "processed-with-errors",
        "flattened",
        "unchanged",
        "completed",
    }:
        return "✓"
    if value in {
        "fail",
        "failed",
        "error",
        "timeout",
        "missing-code-dir",
        "structure-mismatch",
    }:
        return "✗"
    return "•"


def _bool_icon(value: Any) -> str:
    return "✓" if bool(value) else "✗"


def _summarise_validation(validate_data: Optional[dict]) -> tuple[int, int, int]:
    if not validate_data:
        return 0, 0, 0
    steps = validate_data.get("steps", [])
    passed = sum(1 for step in steps if step.get("status") == "pass")
    failed = sum(1 for step in steps if step.get("status") != "pass")
    return len(steps), passed, failed


def _append_pipeline_summary(
    lines: List[str],
    student_dir: Path,
    rename_entry: Optional[dict],
    normalise_entry: Optional[dict],
    diff_entry: Optional[dict],
    diff_data: Optional[dict],
    validate_data: Optional[dict],
    trx_runs: List[dict],
) -> None:
    lines.append("## Overview")
    lines.append("")

    if rename_entry:
        discarded_attempts = int(rename_entry.get("discarded_attempts", 0) or 0)
        lines.append(
            f"- {_status_icon(rename_entry.get('status'))} Rename: {rename_entry.get('status', '-')}"
        )
        lines.append(
            f"  - archives extracted: {rename_entry.get('extracted_files', 0)}"
        )
        lines.append(
            f"  - report matched: {_bool_icon(rename_entry.get('report_matched', False))}"
        )
        lines.append(f"  - older attempts discarded: {discarded_attempts}")
    else:
        lines.append("- • Rename: -")

    if normalise_entry:
        lines.append(
            f"- {_status_icon(normalise_entry.get('status'))} Normalise: {normalise_entry.get('status', '-')}"
        )
        lines.append(
            f"  - chosen root: {normalise_entry.get('chosen_root', '-') or '.'}"
        )
        lines.append(f"  - moved items: {normalise_entry.get('moved_items', 0)}")
        lines.append(f"  - noise removed: {normalise_entry.get('removed_noise', 0)}")
    else:
        lines.append("- • Normalise: -")

    if diff_entry is None and diff_data is not None:
        diff_entry = {
            "status": "success",
            "changed_files": diff_data.get("changed_files", 0),
            "added_files": diff_data.get("added_files", 0),
            "modified_files": diff_data.get("modified_files", 0),
            "removed_files": diff_data.get("removed_files", 0),
        }

    if diff_entry:
        lines.append(
            f"- {_status_icon(diff_entry.get('status'))} Diff: {diff_entry.get('status', '-')}"
        )
        lines.append(f"  - changed files: {diff_entry.get('changed_files', 0)}")
        lines.append(f"  - added: {diff_entry.get('added_files', 0)}")
        lines.append(f"  - modified: {diff_entry.get('modified_files', 0)}")
        lines.append(f"  - removed: {diff_entry.get('removed_files', 0)}")
    else:
        lines.append("- • Diff: -")

    total_steps, steps_passed, steps_failed = _summarise_validation(validate_data)
    if validate_data:
        lines.append(
            f"- {_status_icon(validate_data.get('status'))} Validate: {validate_data.get('status', '-')}"
        )
        lines.append(f"  - steps passed: {steps_passed}/{total_steps}")
        lines.append(f"  - steps failed: {steps_failed}")
    else:
        lines.append("- • Validate: -")

    if trx_runs:
        successful = [run for run in trx_runs if run.get("status") == "success"]
        total = sum(int(run.get("counters", {}).get("total", 0)) for run in successful)
        failed = sum(
            int(run.get("counters", {}).get("failed", 0)) for run in successful
        )
        lines.append(
            f"- {'✓' if failed == 0 else '✗'} Tests: {len(trx_runs)} .trx file(s)"
        )
        lines.append(f"  - passed: {total - failed}/{total}")
        lines.append(f"  - failed: {failed}")
    else:
        lines.append("- • Tests: none found")

    errors_file = report_data_path(student_dir / "errors.txt")
    if errors_file.exists():
        errors = [
            line.strip()
            for line in errors_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        lines.append(
            f"- {'✗' if errors else '✓'} Logged processing issues: {len(errors)}"
        )
    else:
        lines.append("- ✓ Logged processing issues: 0")

    lines.append("")


def _append_validation(lines: List[str], validate_data: Optional[dict]) -> None:
    lines.append("## Checks")
    lines.append("")

    if not validate_data:
        lines.append("- • Validation: none")
        lines.append("")
        return

    steps = validate_data.get("steps", [])
    if not steps:
        lines.append(
            f"- {_status_icon(validate_data.get('status'))} Validation: no steps recorded"
        )
        lines.append("")
        return

    for step in steps:
        summary = (
            f"- {_status_icon(step.get('status'))} {step.get('name', 'unknown')}: "
            f"{step.get('status', '-')} "
            f"({step.get('type', '-')}, exit {step.get('exit_code', '-')}, "
            f"{_format_duration_seconds(step.get('duration_s'))})"
        )
        detail = step.get("stderr") or step.get("diff")
        if detail:
            first_line = str(detail).strip().splitlines()[0]
            if first_line:
                summary += f" - {first_line[:120]}"
        lines.append(summary)
    lines.append("")


def _append_trx_results(
    lines: List[str], student_dir: Path, trx_runs: List[dict]
) -> None:
    lines.append("## Tests")
    lines.append("")

    if not trx_runs:
        lines.append("- • No `.trx` files found under `code/`.")
        lines.append("")
        return

    for run in trx_runs:
        rel_path = Path(run["path"]).relative_to(student_dir).as_posix()
        lines.append(f"### {rel_path}")
        if run.get("status") != "success":
            lines.append(f"- ✗ Parse error: {run.get('error', 'unknown error')}")
            lines.append("")
            continue

        counters = run.get("counters", {})
        total = int(counters.get("total", 0))
        passed = int(counters.get("passed", 0))
        failed_count = int(counters.get("failed", 0))
        lines.append(
            f"- {'✓' if failed_count == 0 else '✗'} Summary: "
            f"{passed}/{total} passed, failed: {failed_count}, "
            f"errors: {counters.get('error', '0')}, timeout: {counters.get('timeout', '0')}"
        )

        failed = run.get("failed", [])
        if failed:
            lines.append("- Failed tests:")
            for test in failed:
                summary = f"  {test['name']} ({test['outcome']}"
                if test.get("duration_s") is not None:
                    summary += f", {_format_duration_seconds(test['duration_s'])}"
                summary += ")"
                if test.get("error_message"):
                    summary += (
                        f" - {str(test['error_message']).strip().splitlines()[0][:120]}"
                    )
                lines.append(summary)
        else:
            lines.append("- Failed tests: none")

        lines.append("")


def _append_diff(lines: List[str], diff_data: Optional[dict]) -> None:
    lines.append("## Code Changes")
    lines.append("")

    if not diff_data:
        lines.append("- • No diff data found.")
        lines.append("")
        return

    diffs = diff_data.get("diffs", [])
    lines.append(f"- Changed files: {len(diffs)}")
    lines.append(
        f"- Added: {sum(1 for diff in diffs if diff.get('status') == 'added')}"
    )
    lines.append(
        f"- Modified: {sum(1 for diff in diffs if diff.get('status') == 'modified')}"
    )
    lines.append(
        f"- Removed: {sum(1 for diff in diffs if diff.get('status') == 'removed')}"
    )
    lines.append("")

    if not diffs:
        lines.append("- ✓ No code differences detected against starter.")
        lines.append("")
        return

    for diff in diffs:
        lines.append(
            f"### {diff.get('path', '<unknown>')} "
            f"({_status_icon(diff.get('status'))} {diff.get('status', '-')})"
        )
        lines.append(
            f"Insertions: {diff.get('insertions', 0)}, "
            f"Deletions: {diff.get('deletions', 0)}"
        )
        lines.append("")
        lines.append("```diff")
        lines.append(str(diff.get("snippet", "")).rstrip("\n"))
        lines.append("```")
        lines.append("")


def write_student_pipeline_report(student_dir: Path) -> Path:
    """Refresh the per-student markdown report from available pipeline artifacts."""
    student_dir = Path(student_dir)
    submissions_dir = student_dir.parent

    rename_index = _index_summary(submissions_dir / "rename_summary.json")
    normalise_index = _index_summary(submissions_dir / "normalise_summary.json")
    diff_index = _index_summary(submissions_dir / "code_diff_summary.json")
    validate_data = _load_json(student_dir / "validate_results.json")
    diff_data = _load_json(student_dir / "code_diff.json")
    trx_runs = _collect_trx_runs(student_dir)

    lines: List[str] = [f"# Submission Pipeline Report: {student_dir.name}", ""]
    _append_pipeline_summary(
        lines,
        student_dir,
        rename_index.get(student_dir.name),
        normalise_index.get(student_dir.name),
        diff_index.get(student_dir.name),
        diff_data,
        validate_data,
        trx_runs,
    )
    _append_validation(lines, validate_data)
    _append_trx_results(lines, student_dir, trx_runs)
    _append_diff(lines, diff_data)

    report_path = student_report_path(student_dir)
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path
