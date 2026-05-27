"""Build Blackboard upload CSVs from GitHub Classroom grade exports."""

from __future__ import annotations

import csv
import json
import logging
import math
import subprocess
import urllib.parse
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import escape
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from tqdm import tqdm

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python 3.8 compatibility
    ZoneInfo = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_GITHUB_REQUIRED_COLUMNS: Set[str] = {
    "assignment_name",
    "github_username",
    "roster_identifier",
    "points_awarded",
    "points_available",
}

_BLACKBOARD_STANDARD_COLUMNS: Set[str] = {
    "Last Name",
    "First Name",
    "Username",
    "Student ID",
    "Last Access",
    "Availability",
}

_SUBMISSION_TIMESTAMP_SOURCES: Set[str] = {"csv", "latest-commit"}


@dataclass
class AssignmentGradeSummary:
    file: str
    assignment_name: str
    rows: int
    rostered_students: int
    passed_students: int
    failed_students: int
    rows_without_roster_identifier: int
    duplicate_student_rows: int
    unmatched_student_ids: List[str] = field(default_factory=list)


@dataclass
class StudentGradeResult:
    student_id: str
    username: str
    first_name: str
    last_name: str
    passed_tasks: int
    total_tasks: int
    score: str


@dataclass
class ScoreHistogramBucket:
    score: str
    label: str
    count: int


@dataclass
class UnmatchedGithubHandle:
    assignment_name: str
    file: str
    github_username: str
    student_repository_name: str
    student_repository_url: str
    submission_timestamp: str
    points_awarded: str
    points_available: str


@dataclass
class GithubClassroomSummary:
    input_dir: str
    template_file: str
    output_file: str
    summary_file: str
    histogram_file: str
    histogram_svg_file: str
    unmatched_handles_file: str
    admin_report_file: Optional[str]
    deadline: Optional[str]
    late_submission_count: int
    submission_timestamp_source: Optional[str]
    grade_column: str
    student_id_column: str
    assignment_files: List[str]
    total_assignments: int
    total_students: int
    matched_students: int
    rows_without_roster_identifier: int
    unmatched_grade_student_ids: List[str]
    histogram: List[ScoreHistogramBucket]
    unmatched_handles: List[UnmatchedGithubHandle]
    assignments: List[AssignmentGradeSummary]
    results: List[StudentGradeResult]


@dataclass
class _AssignmentGrades:
    path: Path
    assignment_name: str
    rows: int
    student_passes: Dict[str, bool]
    student_rows: Dict[str, Dict[str, str]]
    unmatched_handles: List[UnmatchedGithubHandle]
    rows_without_roster_identifier: int
    duplicate_student_rows: int


def _normalise_student_id(value: object) -> str:
    text = str(value or "").strip()
    if "@" in text:
        text = text.split("@", 1)[0]
    return text.strip()


def _parse_decimal(value: object) -> Optional[Decimal]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _row_is_pass(row: Dict[str, str]) -> bool:
    awarded = _parse_decimal(row.get("points_awarded"))
    available = _parse_decimal(row.get("points_available"))
    if awarded is None or available is None or available <= 0:
        return False
    return awarded >= available


def _format_score(passed_tasks: int, total_tasks: int) -> str:
    if total_tasks <= 0:
        raise ValueError("At least one GitHub Classroom grade CSV is required")

    score = (Decimal(passed_tasks) * Decimal(100)) / Decimal(total_tasks)
    return _format_decimal_score(score)


def _format_decimal_score(score: Decimal) -> str:
    rounded = score.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(rounded, "f").rstrip("0").rstrip(".") or "0"


def _format_average_mark(total_mark: int, total_tasks: int) -> str:
    if total_tasks <= 0:
        raise ValueError("At least one GitHub Classroom grade CSV is required")
    return _format_decimal_score(Decimal(total_mark) / Decimal(total_tasks))


def _parse_timestamp(value: object) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None

    if text.endswith(" UTC"):
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S UTC")
        return parsed.replace(tzinfo=timezone.utc)

    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"

    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _parse_deadline(value: str) -> datetime:
    text = value.strip()
    if not text:
        raise ValueError("Deadline cannot be empty")

    if text.endswith(" UTC"):
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S UTC")
        return parsed.replace(tzinfo=timezone.utc)

    parts = text.rsplit(" ", 1)
    if len(parts) == 2 and "/" in parts[1]:
        if ZoneInfo is None:
            raise ValueError(
                "Timezone names such as Europe/London require Python 3.9+; "
                "use an ISO-8601 offset instead, e.g. 2026-05-12T17:00:00+01:00."
            )
        parsed = datetime.fromisoformat(parts[0])
        if parsed.tzinfo is not None:
            return parsed
        return parsed.replace(tzinfo=ZoneInfo(parts[1]))

    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"

    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(
            "Deadline must include a timezone, e.g. 2026-05-12T17:00:00+01:00."
        )
    return parsed


def _days_late(submitted_at: Optional[datetime], deadline: datetime) -> Optional[int]:
    if submitted_at is None:
        return None
    delta_seconds = (submitted_at - deadline).total_seconds()
    if delta_seconds <= 0:
        return 0
    return math.ceil(delta_seconds / 86400)


def _github_repository_full_name(repository_url: str) -> str:
    text = repository_url.strip()
    if not text:
        raise ValueError(
            "Cannot look up latest commit timestamp without a repository URL"
        )

    if text.startswith("git@github.com:"):
        repo_path = text[len("git@github.com:") :]
        if repo_path.endswith(".git"):
            repo_path = repo_path[:-4]
        parts = repo_path.split("/")
    else:
        parsed = urllib.parse.urlparse(text)
        if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
            raise ValueError(f"Unsupported GitHub repository URL: {repository_url}")
        parts = [part for part in parsed.path.split("/") if part]

    if len(parts) < 2:
        raise ValueError(
            f"Unable to determine GitHub repository from URL: {repository_url}"
        )

    owner = parts[0]
    repo = parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    return f"{owner}/{repo}"


def _lookup_latest_commit_timestamp(repository_url: str) -> str:
    repo_full_name = _github_repository_full_name(repository_url)
    command = [
        "gh",
        "api",
        f"repos/{repo_full_name}/commits",
        "--jq",
        ".[0].commit.committer.date",
    ]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            text=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            "Unable to look up GitHub commit timestamps because the gh CLI was "
            "not found. Install gh or rerun with --submission-timestamp-source csv."
        ) from exc

    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"gh api failed while looking up {repo_full_name}: {detail}")

    timestamp = result.stdout.strip()
    if not timestamp:
        raise RuntimeError(
            f"gh api returned no latest commit timestamp for {repo_full_name}"
        )
    return timestamp


def _has_submission_record(submission_row: Dict[str, str], passed: bool) -> bool:
    return bool(str(submission_row.get("submission_timestamp", ""))) or passed


def _load_csv(path: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    if not fieldnames:
        raise ValueError(f"CSV has no header row: {path}")
    return fieldnames, rows


def _load_assignment(path: Path) -> _AssignmentGrades:
    fieldnames, rows = _load_csv(path)
    missing = sorted(_GITHUB_REQUIRED_COLUMNS.difference(fieldnames))
    if missing:
        raise ValueError(
            f"{path} is missing GitHub Classroom columns: {', '.join(missing)}"
        )

    student_passes: Dict[str, bool] = {}
    student_rows: Dict[str, Dict[str, str]] = {}
    unmatched_handles: List[UnmatchedGithubHandle] = []
    missing_roster = 0
    duplicate_rows = 0
    assignment_name = path.stem

    for row in rows:
        if row.get("assignment_name"):
            assignment_name = str(row["assignment_name"])

        student_id = _normalise_student_id(row.get("roster_identifier"))
        if not student_id:
            missing_roster += 1
            unmatched_handles.append(
                UnmatchedGithubHandle(
                    assignment_name=assignment_name,
                    file=str(path),
                    github_username=str(row.get("github_username", "")),
                    student_repository_name=str(row.get("student_repository_name", "")),
                    student_repository_url=str(row.get("student_repository_url", "")),
                    submission_timestamp=str(row.get("submission_timestamp", "")),
                    points_awarded=str(row.get("points_awarded", "")),
                    points_available=str(row.get("points_available", "")),
                )
            )
            continue

        passed = _row_is_pass(row)
        if student_id in student_passes:
            duplicate_rows += 1
            student_passes[student_id] = student_passes[student_id] or passed
            if passed or not student_rows[student_id].get("submission_timestamp"):
                student_rows[student_id] = dict(row)
        else:
            student_passes[student_id] = passed
            student_rows[student_id] = dict(row)

    return _AssignmentGrades(
        path=path,
        assignment_name=assignment_name,
        rows=len(rows),
        student_passes=student_passes,
        student_rows=student_rows,
        unmatched_handles=unmatched_handles,
        rows_without_roster_identifier=missing_roster,
        duplicate_student_rows=duplicate_rows,
    )


def _detect_student_id_column(
    fieldnames: Sequence[str], requested: Optional[str]
) -> str:
    if requested:
        if requested not in fieldnames:
            raise ValueError(f"Student ID column not found in template: {requested}")
        return requested

    for candidate in ("Student ID", "Username"):
        if candidate in fieldnames:
            return candidate

    raise ValueError(
        "Unable to find a student ID column in the Blackboard template. "
        "Use --student-id-column."
    )


def _detect_grade_column(fieldnames: Sequence[str], requested: Optional[str]) -> str:
    if requested:
        if requested in fieldnames:
            return requested

        requested_lower = requested.lower()
        matches = [name for name in fieldnames if name.lower() == requested_lower]
        if len(matches) == 1:
            return matches[0]

        raise ValueError(f"Grade column not found in template: {requested}")

    candidates = [
        name for name in fieldnames if name not in _BLACKBOARD_STANDARD_COLUMNS
    ]
    score_candidates = [
        name
        for name in candidates
        if "[total pts:" in name.lower() and "score" in name.lower()
    ]

    if len(score_candidates) == 1:
        return score_candidates[0]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise ValueError(
            "Unable to find a grade column in the Blackboard template. "
            "Use --grade-column."
        )

    raise ValueError(
        "Multiple possible grade columns found in the Blackboard template. "
        "Use --grade-column with one of: " + ", ".join(candidates)
    )


def _discover_grade_files(
    input_dir: Path, pattern: str, template_file: Path
) -> List[Path]:
    files = [
        path
        for path in sorted(input_dir.glob(pattern))
        if path.is_file() and path.resolve() != template_file.resolve()
    ]
    if not files:
        raise FileNotFoundError(
            f"No GitHub Classroom grade CSVs found in {input_dir} matching {pattern!r}"
        )
    return files


def _score_sort_key(score: str) -> Tuple[int, Decimal]:
    if score == "":
        return (0, Decimal("-1"))
    return (1, Decimal(score))


def _score_label(score: str) -> str:
    return "No submissions" if score == "" else score


def _build_histogram(results: List[StudentGradeResult]) -> List[ScoreHistogramBucket]:
    counts = Counter(result.score for result in results)
    return [
        ScoreHistogramBucket(
            score=score, label=_score_label(score), count=counts[score]
        )
        for score in sorted(counts, key=_score_sort_key)
    ]


def _write_histogram_csv(path: Path, histogram: List[ScoreHistogramBucket]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["score", "label", "count"])
        writer.writeheader()
        for bucket in histogram:
            writer.writerow(
                {
                    "score": bucket.score,
                    "label": bucket.label,
                    "count": bucket.count,
                }
            )


def _write_histogram_svg(path: Path, histogram: List[ScoreHistogramBucket]) -> None:
    width = 860
    height = 420
    margin_left = 70
    margin_right = 30
    margin_top = 44
    margin_bottom = 82
    chart_width = width - margin_left - margin_right
    chart_height = height - margin_top - margin_bottom
    max_count = max((bucket.count for bucket in histogram), default=1)
    bar_gap = 12
    bar_width = (
        max(16, int((chart_width - (len(histogram) - 1) * bar_gap) / len(histogram)))
        if histogram
        else chart_width
    )

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<text x="28" y="28" font-family="Arial, sans-serif" font-size="18" font-weight="700" fill="#24292f">GitHub Classroom Grade Histogram</text>',
        f'<line x1="{margin_left}" y1="{margin_top + chart_height}" x2="{width - margin_right}" y2="{margin_top + chart_height}" stroke="#8c959f" stroke-width="1"/>',
        f'<line x1="{margin_left}" y1="{margin_top}" x2="{margin_left}" y2="{margin_top + chart_height}" stroke="#8c959f" stroke-width="1"/>',
    ]

    for index, bucket in enumerate(histogram):
        x = margin_left + index * (bar_width + bar_gap)
        bar_height = int((bucket.count / max_count) * chart_height) if max_count else 0
        y = margin_top + chart_height - bar_height
        label = escape(bucket.label)
        count = str(bucket.count)
        lines.extend(
            [
                f'<rect x="{x}" y="{y}" width="{bar_width}" height="{bar_height}" fill="#2f80ed"/>',
                f'<text x="{x + bar_width / 2:.1f}" y="{max(16, y - 7)}" text-anchor="middle" font-family="Arial, sans-serif" font-size="12" fill="#24292f">{count}</text>',
                f'<text x="{x + bar_width / 2:.1f}" y="{margin_top + chart_height + 22}" text-anchor="middle" font-family="Arial, sans-serif" font-size="12" fill="#24292f">{label}</text>',
            ]
        )

    lines.append("</svg>")
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_unmatched_handles_csv(
    path: Path, unmatched_handles: List[UnmatchedGithubHandle]
) -> None:
    fieldnames = [
        "assignment_name",
        "file",
        "github_username",
        "student_repository_name",
        "student_repository_url",
        "submission_timestamp",
        "points_awarded",
        "points_available",
    ]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for handle in unmatched_handles:
            writer.writerow(
                {
                    "assignment_name": handle.assignment_name,
                    "file": handle.file,
                    "github_username": handle.github_username,
                    "student_repository_name": handle.student_repository_name,
                    "student_repository_url": handle.student_repository_url,
                    "submission_timestamp": handle.submission_timestamp,
                    "points_awarded": handle.points_awarded,
                    "points_available": handle.points_available,
                }
            )


def _collect_latest_commit_repository_urls(
    template_rows: List[Dict[str, str]],
    student_id_column: str,
    assignments: List[_AssignmentGrades],
) -> List[str]:
    repository_urls: Set[str] = set()
    for template_row in template_rows:
        student_id = _normalise_student_id(template_row.get(student_id_column))
        for assignment in assignments:
            submission_row = assignment.student_rows.get(student_id)
            if not submission_row:
                continue

            passed = assignment.student_passes.get(student_id, False)
            if _has_submission_record(submission_row, passed):
                repository_urls.add(
                    str(submission_row.get("student_repository_url", ""))
                )

    return sorted(repository_urls)


def _fetch_latest_commit_timestamp_cache(
    repository_urls: List[str],
    latest_commit_timestamp_lookup: Callable[[str], str],
) -> Dict[str, str]:
    timestamp_cache: Dict[str, str] = {}
    for repository_url in tqdm(
        repository_urls,
        desc="Fetching GitHub commit timestamps",
        unit="repo",
    ):
        timestamp_cache[repository_url] = latest_commit_timestamp_lookup(repository_url)
    return timestamp_cache


def _write_admin_report_csv(
    path: Path,
    template_rows: List[Dict[str, str]],
    student_id_column: str,
    assignments: List[_AssignmentGrades],
    deadline: datetime,
    submission_timestamp_source: str,
    latest_commit_timestamp_lookup: Callable[[str], str],
) -> int:
    if submission_timestamp_source not in _SUBMISSION_TIMESTAMP_SOURCES:
        raise ValueError(
            "Submission timestamp source must be one of: "
            + ", ".join(sorted(_SUBMISSION_TIMESTAMP_SOURCES))
        )

    fieldnames = [
        "student_id",
        "username",
        "first_name",
        "last_name",
        "deadline",
        "portfolio_merit_mark",
        "portfolio_late_mark",
    ]
    for assignment in assignments:
        fieldnames.extend(
            [
                f"{assignment.assignment_name} github_username",
                f"{assignment.assignment_name} submission_timestamp",
                f"{assignment.assignment_name} submission_timestamp_source",
                f"{assignment.assignment_name} classroom_submission_timestamp",
                f"{assignment.assignment_name} days_late",
                f"{assignment.assignment_name} merit_mark",
                f"{assignment.assignment_name} late_mark",
                f"{assignment.assignment_name} points_awarded",
                f"{assignment.assignment_name} points_available",
                f"{assignment.assignment_name} student_repository_url",
            ]
        )

    rows: List[Dict[str, object]] = []
    late_submission_count = 0
    total_tasks = len(assignments)
    deadline_text = deadline.isoformat()
    latest_commit_timestamp_cache: Dict[str, str] = {}
    if submission_timestamp_source == "latest-commit":
        latest_commit_timestamp_cache = _fetch_latest_commit_timestamp_cache(
            _collect_latest_commit_repository_urls(
                template_rows,
                student_id_column,
                assignments,
            ),
            latest_commit_timestamp_lookup,
        )

    for template_row in template_rows:
        student_id = _normalise_student_id(template_row.get(student_id_column))
        row: Dict[str, object] = {
            "student_id": student_id,
            "username": str(template_row.get("Username", "")),
            "first_name": str(template_row.get("First Name", "")),
            "last_name": str(template_row.get("Last Name", "")),
            "deadline": deadline_text,
        }
        total_merit_mark = 0
        total_late_mark = 0

        for assignment in assignments:
            submission_row = assignment.student_rows.get(student_id)
            passed = assignment.student_passes.get(student_id, False)
            merit_mark = 100 if passed else 0
            submission_timestamp = ""
            classroom_submission_timestamp = ""
            days_late_value: Optional[int] = None
            github_username = ""
            points_awarded = ""
            points_available = ""
            student_repository_url = ""

            if submission_row:
                classroom_submission_timestamp = str(
                    submission_row.get("submission_timestamp", "")
                )
                has_submission_record = _has_submission_record(submission_row, passed)
                github_username = str(submission_row.get("github_username", ""))
                points_awarded = str(submission_row.get("points_awarded", ""))
                points_available = str(submission_row.get("points_available", ""))
                student_repository_url = str(
                    submission_row.get("student_repository_url", "")
                )
                if has_submission_record:
                    if submission_timestamp_source == "csv":
                        submission_timestamp = classroom_submission_timestamp
                    else:
                        submission_timestamp = latest_commit_timestamp_cache[
                            student_repository_url
                        ]

                    submitted_at = _parse_timestamp(submission_timestamp)
                    days_late_value = _days_late(submitted_at, deadline)

            penalty_days = days_late_value or 0
            late_mark = max(0, merit_mark - (penalty_days * 10))
            if penalty_days > 0:
                late_submission_count += 1

            total_merit_mark += merit_mark
            total_late_mark += late_mark

            prefix = assignment.assignment_name
            row.update(
                {
                    f"{prefix} github_username": github_username,
                    f"{prefix} submission_timestamp": submission_timestamp,
                    f"{prefix} submission_timestamp_source": (
                        submission_timestamp_source if submission_timestamp else ""
                    ),
                    f"{prefix} classroom_submission_timestamp": (
                        classroom_submission_timestamp
                    ),
                    f"{prefix} days_late": (
                        "" if days_late_value is None else days_late_value
                    ),
                    f"{prefix} merit_mark": merit_mark,
                    f"{prefix} late_mark": late_mark,
                    f"{prefix} points_awarded": points_awarded,
                    f"{prefix} points_available": points_available,
                    f"{prefix} student_repository_url": student_repository_url,
                }
            )

        row["portfolio_merit_mark"] = _format_average_mark(
            total_merit_mark, total_tasks
        )
        row["portfolio_late_mark"] = _format_average_mark(total_late_mark, total_tasks)
        rows.append(row)

    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return late_submission_count


def build_github_classroom_gradebook(
    input_dir: str,
    template_file: str,
    output_file: Optional[str] = None,
    grade_column: Optional[str] = None,
    student_id_column: Optional[str] = None,
    pattern: str = "*-grades-*.csv",
    summary_file: Optional[str] = None,
    deadline: Optional[str] = None,
    admin_report_file: Optional[str] = None,
    submission_timestamp_source: str = "latest-commit",
    latest_commit_timestamp_lookup: Callable[[str], str] = (
        _lookup_latest_commit_timestamp
    ),
) -> GithubClassroomSummary:
    """Aggregate pass/fail GitHub Classroom exports into a Blackboard CSV.

    Each grade CSV counts as one task. A student passes a task when
    points_awarded is at least points_available. Missing rows count as fails
    for that task because the final score is scaled over all discovered tasks.
    """
    input_path = Path(input_dir)
    template_path = Path(template_file)

    if not input_path.is_dir():
        raise FileNotFoundError(f"Input directory not found: {input_path}")
    if not template_path.is_file():
        raise FileNotFoundError(f"Blackboard template not found: {template_path}")

    fieldnames, template_rows = _load_csv(template_path)
    target_grade_column = _detect_grade_column(fieldnames, grade_column)
    target_student_id_column = _detect_student_id_column(fieldnames, student_id_column)

    grade_files = _discover_grade_files(input_path, pattern, template_path)
    assignments = [_load_assignment(path) for path in grade_files]
    total_tasks = len(assignments)

    output_path = (
        Path(output_file) if output_file else input_path / "blackboard_upload.csv"
    )
    summary_path = (
        Path(summary_file)
        if summary_file
        else output_path.with_name(f"{output_path.stem}_summary.json")
    )
    histogram_path = output_path.with_name(f"{output_path.stem}_histogram.csv")
    histogram_svg_path = output_path.with_name(f"{output_path.stem}_histogram.svg")
    unmatched_handles_path = output_path.with_name(
        f"{output_path.stem}_unmatched_handles.csv"
    )
    admin_report_path = (
        Path(admin_report_file)
        if admin_report_file
        else output_path.with_name(f"{output_path.stem}_admin_report.csv")
    )
    if admin_report_file and deadline is None:
        raise ValueError("--admin-output requires --deadline")
    if submission_timestamp_source not in _SUBMISSION_TIMESTAMP_SOURCES:
        raise ValueError(
            "Submission timestamp source must be one of: "
            + ", ".join(sorted(_SUBMISSION_TIMESTAMP_SOURCES))
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)

    template_student_ids = {
        _normalise_student_id(row.get(target_student_id_column))
        for row in template_rows
        if _normalise_student_id(row.get(target_student_id_column))
    }
    pass_counts: Dict[str, int] = {student_id: 0 for student_id in template_student_ids}
    matched_student_ids: Set[str] = set()
    unmatched_grade_student_ids: Set[str] = set()
    unmatched_handles: List[UnmatchedGithubHandle] = []
    assignment_summaries: List[AssignmentGradeSummary] = []

    for assignment in assignments:
        assignment_student_ids = set(assignment.student_passes)
        matched_ids = assignment_student_ids.intersection(template_student_ids)
        unmatched_ids = sorted(assignment_student_ids.difference(template_student_ids))

        matched_student_ids.update(matched_ids)
        unmatched_grade_student_ids.update(unmatched_ids)
        unmatched_handles.extend(assignment.unmatched_handles)

        for student_id in matched_ids:
            if assignment.student_passes[student_id]:
                pass_counts[student_id] += 1

        passed_students = sum(
            1
            for student_id, passed in assignment.student_passes.items()
            if student_id in template_student_ids and passed
        )
        rostered_students = len(matched_ids)

        assignment_summaries.append(
            AssignmentGradeSummary(
                file=str(assignment.path),
                assignment_name=assignment.assignment_name,
                rows=assignment.rows,
                rostered_students=rostered_students,
                passed_students=passed_students,
                failed_students=rostered_students - passed_students,
                rows_without_roster_identifier=assignment.rows_without_roster_identifier,
                duplicate_student_rows=assignment.duplicate_student_rows,
                unmatched_student_ids=unmatched_ids,
            )
        )

    results: List[StudentGradeResult] = []
    for row in template_rows:
        student_id = _normalise_student_id(row.get(target_student_id_column))
        passed_tasks = pass_counts.get(student_id, 0)
        score = (
            _format_score(passed_tasks, total_tasks)
            if student_id in matched_student_ids
            else ""
        )
        row[target_grade_column] = score

        results.append(
            StudentGradeResult(
                student_id=student_id,
                username=str(row.get("Username", "")),
                first_name=str(row.get("First Name", "")),
                last_name=str(row.get("Last Name", "")),
                passed_tasks=passed_tasks,
                total_tasks=total_tasks,
                score=score,
            )
        )

    with open(output_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(template_rows)

    histogram = _build_histogram(results)
    _write_histogram_csv(histogram_path, histogram)
    _write_histogram_svg(histogram_svg_path, histogram)
    _write_unmatched_handles_csv(unmatched_handles_path, unmatched_handles)
    parsed_deadline = _parse_deadline(deadline) if deadline else None
    late_submission_count = 0
    if parsed_deadline is not None:
        admin_report_path.parent.mkdir(parents=True, exist_ok=True)
        late_submission_count = _write_admin_report_csv(
            admin_report_path,
            template_rows,
            target_student_id_column,
            assignments,
            parsed_deadline,
            submission_timestamp_source,
            latest_commit_timestamp_lookup,
        )

    summary = GithubClassroomSummary(
        input_dir=str(input_path),
        template_file=str(template_path),
        output_file=str(output_path),
        summary_file=str(summary_path),
        histogram_file=str(histogram_path),
        histogram_svg_file=str(histogram_svg_path),
        unmatched_handles_file=str(unmatched_handles_path),
        admin_report_file=str(admin_report_path) if parsed_deadline else None,
        deadline=parsed_deadline.isoformat() if parsed_deadline else None,
        late_submission_count=late_submission_count,
        submission_timestamp_source=(
            submission_timestamp_source if parsed_deadline else None
        ),
        grade_column=target_grade_column,
        student_id_column=target_student_id_column,
        assignment_files=[str(path) for path in grade_files],
        total_assignments=total_tasks,
        total_students=len(template_rows),
        matched_students=len(matched_student_ids),
        rows_without_roster_identifier=sum(
            assignment.rows_without_roster_identifier for assignment in assignments
        ),
        unmatched_grade_student_ids=sorted(unmatched_grade_student_ids),
        histogram=histogram,
        unmatched_handles=unmatched_handles,
        assignments=assignment_summaries,
        results=results,
    )

    with open(summary_path, "w", encoding="utf-8") as fh:
        json.dump(asdict(summary), fh, indent=2)

    logger.info(
        "GitHub Classroom gradebook written to %s (%d students, %d tasks)",
        output_path,
        len(template_rows),
        total_tasks,
    )

    return summary
