"""Remove generated build artifacts from student submissions."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional, Set


@dataclass
class StudentCleanupResult:
    student: str
    status: str
    removed_paths: List[str]
    removed_count: int
    error: Optional[str]


@dataclass
class CleanupSummary:
    submissions_dir: str
    remove_dirs: List[str]
    total_students: int
    processed_students: int
    errored_students: int
    removed_paths: int
    results: List[StudentCleanupResult]


def cleanup_submissions(
    submissions_dir: str,
    remove_dirs: List[str],
    only_students: Optional[Set[str]] = None,
    limit: Optional[int] = None,
) -> CleanupSummary:
    submissions_path = Path(submissions_dir)
    if not submissions_path.is_dir():
        raise FileNotFoundError(f"Submissions directory not found: {submissions_path}")

    student_dirs = sorted(
        d
        for d in submissions_path.iterdir()
        if d.is_dir() and not d.name.startswith(".")
    )
    if only_students is not None:
        student_dirs = [d for d in student_dirs if d.name in only_students]
    if limit is not None:
        student_dirs = student_dirs[:limit]

    results: List[StudentCleanupResult] = []
    errored = 0
    total_removed = 0

    for student_dir in student_dirs:
        code_dir = student_dir / "code"
        search_root = code_dir if code_dir.is_dir() else student_dir
        removed: List[str] = []
        try:
            for dir_name in remove_dirs:
                for candidate in sorted(search_root.rglob(dir_name)):
                    if not candidate.is_dir():
                        continue
                    if any(candidate == Path(existing) for existing in removed):
                        continue
                    removed.append(str(candidate.relative_to(student_dir)))
                    shutil.rmtree(candidate, ignore_errors=False)
            results.append(
                StudentCleanupResult(
                    student=student_dir.name,
                    status="success",
                    removed_paths=removed,
                    removed_count=len(removed),
                    error=None,
                )
            )
            total_removed += len(removed)
        except Exception as exc:
            errored += 1
            results.append(
                StudentCleanupResult(
                    student=student_dir.name,
                    status="error",
                    removed_paths=removed,
                    removed_count=len(removed),
                    error=str(exc),
                )
            )

    summary = CleanupSummary(
        submissions_dir=str(submissions_path),
        remove_dirs=list(remove_dirs),
        total_students=len(student_dirs),
        processed_students=sum(1 for result in results if result.status == "success"),
        errored_students=errored,
        removed_paths=total_removed,
        results=results,
    )
    summary_path = submissions_path / "cleanup_summary.json"
    summary_path.write_text(json.dumps(asdict(summary), indent=2), encoding="utf-8")
    return summary
