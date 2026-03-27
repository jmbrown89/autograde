"""Generate per-student code diffs against starter code."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from difflib import unified_diff
from fnmatch import fnmatch
from pathlib import Path
from typing import Dict, List, Optional, Set
from zipfile import ZipFile

from tqdm import tqdm

logger = logging.getLogger(__name__)

_NOISE_DIRS: Set[str] = {"__MACOSX", "bin", "obj", ".git", ".vs"}
_NOISE_FILES: Set[str] = {".DS_Store"}
_TEXT_SUFFIXES: Set[str] = {
    ".cs",
    ".csproj",
    ".sln",
    ".slnx",
    ".props",
    ".targets",
    ".json",
    ".xml",
    ".md",
    ".txt",
    ".yml",
    ".yaml",
    ".config",
    ".editorconfig",
}
_MAX_DIFF_LINES = 200


@dataclass
class DiffFileResult:
    path: str
    status: str  # added | modified | removed
    insertions: int
    deletions: int
    snippet: str


@dataclass
class StudentDiffResult:
    student: str
    status: str  # success | error
    added_files: int
    modified_files: int
    removed_files: int
    changed_files: int
    report_file: str
    error: Optional[str]


@dataclass
class DiffSummary:
    submissions_dir: str
    starter_zip: str
    total_students: int
    processed_students: int
    errored_students: int
    results: List[StudentDiffResult]


class SubmissionDiffer:
    """Compare normalized student code trees against starter code."""

    def __init__(
        self, starter_zip: Path, include_globs: Optional[List[str]] = None
    ) -> None:
        self.starter_zip = Path(starter_zip)
        self.include_globs = include_globs
        self.starter_files = self._load_starter_files(self.starter_zip)

    def diff(
        self,
        submissions_dir: Path,
        only_students: Optional[Set[str]] = None,
        limit: Optional[int] = None,
    ) -> DiffSummary:
        student_dirs = sorted(
            d
            for d in submissions_dir.iterdir()
            if d.is_dir() and not d.name.startswith(".")
        )

        if only_students is not None:
            student_dirs = [d for d in student_dirs if d.name in only_students]
        if limit is not None:
            student_dirs = student_dirs[:limit]

        results: List[StudentDiffResult] = []
        errored = 0

        for student_dir in tqdm(
            student_dirs, desc="Diffing submissions", unit="student"
        ):
            try:
                result = self._diff_student(student_dir)
            except Exception as exc:
                errored += 1
                result = StudentDiffResult(
                    student=student_dir.name,
                    status="error",
                    added_files=0,
                    modified_files=0,
                    removed_files=0,
                    changed_files=0,
                    report_file=str(student_dir / "code_diff.md"),
                    error=str(exc),
                )
            results.append(result)

        summary = DiffSummary(
            submissions_dir=str(submissions_dir),
            starter_zip=str(self.starter_zip),
            total_students=len(student_dirs),
            processed_students=sum(1 for r in results if r.status == "success"),
            errored_students=errored,
            results=results,
        )

        summary_path = submissions_dir / "code_diff_summary.json"
        with open(summary_path, "w", encoding="utf-8") as fh:
            json.dump(asdict(summary), fh, indent=2)

        return summary

    def _diff_student(self, student_dir: Path) -> StudentDiffResult:
        code_dir = student_dir / "code"
        if not code_dir.is_dir():
            raise FileNotFoundError("code directory not found")

        student_files = self._load_student_files(code_dir)
        diffs = self._build_diffs(self.starter_files, student_files)
        report_path = student_dir / "code_diff.md"
        self._write_report(report_path, student_dir.name, diffs)

        added = sum(1 for d in diffs if d.status == "added")
        modified = sum(1 for d in diffs if d.status == "modified")
        removed = sum(1 for d in diffs if d.status == "removed")

        return StudentDiffResult(
            student=student_dir.name,
            status="success",
            added_files=added,
            modified_files=modified,
            removed_files=removed,
            changed_files=len(diffs),
            report_file=str(report_path),
            error=None,
        )

    def _load_starter_files(self, starter_zip: Path) -> Dict[str, str]:
        if not starter_zip.exists():
            raise FileNotFoundError(f"Starter zip not found: {starter_zip}")

        files: Dict[str, str] = {}
        with ZipFile(starter_zip, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue

                parts = Path(info.filename).parts
                if len(parts) < 2:
                    continue

                rel = Path(*parts[1:]).as_posix()
                if self._skip_rel_path(rel):
                    continue
                if not self._include_rel_path(rel):
                    continue

                data = zf.read(info)
                text = self._decode_text(data, rel)
                if text is None:
                    continue

                files[rel] = text

        return files

    def _load_student_files(self, code_dir: Path) -> Dict[str, str]:
        files: Dict[str, str] = {}
        for file_path in code_dir.rglob("*"):
            if not file_path.is_file():
                continue

            rel = file_path.relative_to(code_dir).as_posix()
            if self._skip_rel_path(rel):
                continue
            if not self._include_rel_path(rel):
                continue

            data = file_path.read_bytes()
            text = self._decode_text(data, rel)
            if text is None:
                continue

            files[rel] = text

        return files

    @staticmethod
    def _skip_rel_path(rel: str) -> bool:
        p = Path(rel)
        if any(part in _NOISE_DIRS for part in p.parts):
            return True
        if p.name in _NOISE_FILES:
            return True
        if p.suffix and p.suffix.lower() not in _TEXT_SUFFIXES:
            return True
        return False

    def _include_rel_path(self, rel: str) -> bool:
        if not self.include_globs:
            return True
        name = Path(rel).name
        return any(
            fnmatch(rel, pattern) or fnmatch(name, pattern)
            for pattern in self.include_globs
        )

    @staticmethod
    def _decode_text(data: bytes, rel: str) -> Optional[str]:
        if b"\x00" in data:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            logger.debug("Skipping non-utf8 file in diff: %s", rel)
            return None

    def _build_diffs(
        self,
        starter_files: Dict[str, str],
        student_files: Dict[str, str],
    ) -> List[DiffFileResult]:
        paths = sorted(set(starter_files).union(student_files))
        results: List[DiffFileResult] = []

        for rel in paths:
            starter_text = starter_files.get(rel)
            student_text = student_files.get(rel)

            if starter_text is None:
                status = "added"
                before = []
                after = student_text.splitlines(keepends=True) if student_text else []
            elif student_text is None:
                status = "removed"
                before = starter_text.splitlines(keepends=True)
                after = []
            elif starter_text != student_text:
                status = "modified"
                before = starter_text.splitlines(keepends=True)
                after = student_text.splitlines(keepends=True)
            else:
                continue

            diff_lines = list(
                unified_diff(
                    before,
                    after,
                    fromfile=f"starter/{rel}",
                    tofile=f"student/{rel}",
                    n=3,
                )
            )

            if len(diff_lines) > _MAX_DIFF_LINES:
                diff_lines = diff_lines[:_MAX_DIFF_LINES]
                diff_lines.append("\n... diff truncated ...\n")

            insertions = sum(
                1
                for line in diff_lines
                if line.startswith("+") and not line.startswith("+++")
            )
            deletions = sum(
                1
                for line in diff_lines
                if line.startswith("-") and not line.startswith("---")
            )

            results.append(
                DiffFileResult(
                    path=rel,
                    status=status,
                    insertions=insertions,
                    deletions=deletions,
                    snippet="".join(diff_lines),
                )
            )

        return results

    @staticmethod
    def _write_report(
        report_path: Path, student: str, diffs: List[DiffFileResult]
    ) -> None:
        lines: List[str] = []
        lines.append(f"# Code Diff Report: {student}\n")

        added = sum(1 for d in diffs if d.status == "added")
        modified = sum(1 for d in diffs if d.status == "modified")
        removed = sum(1 for d in diffs if d.status == "removed")

        lines.append(f"- Changed files: {len(diffs)}")
        lines.append(f"- Added: {added}")
        lines.append(f"- Modified: {modified}")
        lines.append(f"- Removed: {removed}\n")

        if not diffs:
            lines.append("No code differences detected against starter.\n")
        else:
            for diff in diffs:
                lines.append(f"## {diff.path} ({diff.status})")
                lines.append(
                    f"Insertions: {diff.insertions}, Deletions: {diff.deletions}\n"
                )
                lines.append("```diff")
                lines.append(diff.snippet.rstrip("\n"))
                lines.append("```")
                lines.append("")

        report_path.write_text("\n".join(lines), encoding="utf-8")


def _md_to_pdf(md_path, pdf_path):
    try:
        import markdown
        import pdfkit
    except ImportError:
        print(
            "✗ PDF generation requires 'markdown' and 'pdfkit'. Install with: pip install markdown pdfkit\nAlso install wkhtmltopdf from https://wkhtmltopdf.org/downloads.html and ensure it is in your PATH."
        )
        return
    text = Path(md_path).read_text(encoding="utf-8")
    html = markdown.markdown(text, extensions=["fenced_code", "codehilite"])
    try:
        pdfkit.from_string(html, str(pdf_path))
    except OSError as e:
        print(
            f"✗ PDF generation failed: {e}\nMake sure wkhtmltopdf is installed and in your PATH."
        )


def diff_submissions(
    submissions_dir: str,
    starter_zip: str,
    only_students: Optional[Set[str]] = None,
    limit: Optional[int] = None,
    include_globs: Optional[List[str]] = None,
    pdf: bool = False,
) -> DiffSummary:
    submissions_path = Path(submissions_dir)
    if not submissions_path.is_dir():
        raise FileNotFoundError(f"Submissions directory not found: {submissions_path}")

    differ = SubmissionDiffer(Path(starter_zip), include_globs=include_globs)
    summary = differ.diff(submissions_path, only_students=only_students, limit=limit)
    if pdf:
        for result in summary.results:
            if result.status == "success":
                md_path = Path(result.report_file)
                pdf_path = md_path.with_suffix(".pdf")
                _md_to_pdf(md_path, pdf_path)
    return summary
