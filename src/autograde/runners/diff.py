"""Generate per-student code diffs against starter code."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from difflib import unified_diff
from fnmatch import fnmatch
from pathlib import Path
from typing import Dict, List, Optional, Set
from zipfile import ZipFile

from tqdm import tqdm

from .student_report import (
    report_data_path,
    student_report_path,
    write_student_pipeline_report,
)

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
                    report_file=str(student_report_path(student_dir)),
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
        with open(report_data_path(summary_path), "w", encoding="utf-8") as fh:
            json.dump(asdict(summary), fh, indent=2)

        return summary

    def _diff_student(self, student_dir: Path) -> StudentDiffResult:
        code_dir = student_dir / "code"
        if not code_dir.is_dir():
            raise FileNotFoundError("code directory not found")

        student_files = self._load_student_files(code_dir)
        diffs = self._build_diffs(self.starter_files, student_files)
        diff_json_path = report_data_path(student_dir / "code_diff.json")
        self._write_diff_json(diff_json_path, student_dir.name, diffs)
        report_path = write_student_pipeline_report(student_dir)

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
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            logger.debug("Skipping non-utf8 file in diff: %s", rel)
            return None
        return text.replace("\r\n", "\n").replace("\r", "\n")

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
    def _write_diff_json(
        report_path: Path, student: str, diffs: List[DiffFileResult]
    ) -> None:
        payload = {
            "student": student,
            "changed_files": len(diffs),
            "added_files": sum(1 for d in diffs if d.status == "added"),
            "modified_files": sum(1 for d in diffs if d.status == "modified"),
            "removed_files": sum(1 for d in diffs if d.status == "removed"),
            "diffs": [asdict(diff) for diff in diffs],
        }
        report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


_REPORT_PDF_CSS = """
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
  color: #24292f;
  background: #ffffff;
  line-height: 1.55;
  margin: 0 auto;
  max-width: 900px;
  padding: 28px 32px 56px;
  font-size: 13px;
}
h1, h2, h3 { color: #1f2328; line-height: 1.25; margin-top: 1.6em; }
h1 { font-size: 2em; border-bottom: 1px solid #d0d7de; padding-bottom: 0.3em; }
h2 { font-size: 1.5em; border-bottom: 1px solid #d0d7de; padding-bottom: 0.25em; }
h3 { font-size: 1.2em; }
code, pre { font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace; }
pre {
  background: #f6f8fa;
  border: 1px solid #d0d7de;
  border-radius: 6px;
  padding: 12px 14px;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  font-size: 10.5px;
  line-height: 1.35;
}
code {
  background: rgba(175,184,193,0.2);
  border-radius: 4px;
  padding: 0.15em 0.35em;
  font-size: 0.92em;
}
pre code {
  background: transparent;
  padding: 0;
  font-size: inherit;
}
pre.sourceCode.diff,
pre > code.sourceCode.diff {
  color: #111111;
}
pre.sourceCode.diff span,
pre > code.sourceCode.diff span {
  color: #111111 !important;
  font-style: normal !important;
  font-weight: 400 !important;
}
pre.sourceCode.diff span.st,
pre > code.sourceCode.diff span.st {
  color: #c62828 !important;
}
pre.sourceCode.diff span.va,
pre > code.sourceCode.diff span.va {
  color: #2e7d32 !important;
}
pre.sourceCode.diff span.dt,
pre.sourceCode.diff span.kw,
pre > code.sourceCode.diff span.dt,
pre > code.sourceCode.diff span.kw {
  color: #111111 !important;
}
blockquote {
  color: #57606a;
  border-left: 0.25em solid #d0d7de;
  padding: 0 1em;
  margin: 0;
}
table {
  border-collapse: collapse;
  width: 100%;
}
table th, table td {
  border: 1px solid #d0d7de;
  padding: 6px 13px;
}
ul, ol { padding-left: 1.5em; }
.sourceCode { background: #f6f8fa; }
@page {
  size: A4;
  margin: 20mm;
}
"""


def _md_to_pdf(md_path: Path, pdf_path: Path) -> None:
    pandoc = shutil.which("pandoc")
    if pandoc is None:
        print("✗ PDF generation requires pandoc to be installed and on PATH.")
        return
    title = "Submission Report"

    with tempfile.TemporaryDirectory(prefix="autograde-report-") as tmp:
        tmp_path = Path(tmp)
        html_path = tmp_path / "report.html"
        css_path = tmp_path / "report.css"
        css_path.write_text(_REPORT_PDF_CSS, encoding="utf-8")

        html_cmd = [
            pandoc,
            str(md_path),
            "--from=gfm",
            "--to=html5",
            "--standalone",
            "--highlight-style=pygments",
            "--metadata",
            f"title={title}",
            f"--css={css_path.name}",
            f"--output={html_path}",
        ]
        subprocess.run(html_cmd, check=True)

        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        if chrome is not None:
            chrome_cmd = [
                chrome,
                "--headless",
                "--disable-gpu",
                "--no-sandbox",
                f"--print-to-pdf={pdf_path}",
                html_path.as_uri(),
            ]
            try:
                subprocess.run(
                    chrome_cmd,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return
            except Exception:
                logger.warning(
                    "Chrome PDF rendering failed for %s; falling back to pdflatex",
                    md_path,
                )

        pdf_engine = shutil.which("xelatex") and "xelatex" or "pdflatex"
        try:
            latex_cmd = [
                pandoc,
                str(md_path),
                "--from=gfm",
                f"--pdf-engine={pdf_engine}",
                "--highlight-style=pygments",
                "--metadata",
                f"title={title}",
                "-V",
                "geometry:margin=20mm",
                f"--output={pdf_path}",
            ]
            subprocess.run(latex_cmd, check=True)
        except Exception as e:
            print(f"✗ PDF generation failed: {e}")


def _render_report_pdf(md_path: Path) -> None:
    pdf_path = md_path.with_suffix(".pdf")
    if not str(md_path).startswith("\\\\?\\"):
        _md_to_pdf(md_path, pdf_path)
        return

    # External renderers may not support extended Windows paths.
    with tempfile.TemporaryDirectory(prefix="autograde-") as tmp:
        source = Path(tmp) / "report.md"
        output = source.with_suffix(".pdf")
        shutil.copyfile(md_path, source)
        _md_to_pdf(source, output)
        if output.is_file():
            shutil.copyfile(output, pdf_path)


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
        pdf_results = [
            result for result in summary.results if result.status == "success"
        ]
        for result in tqdm(
            pdf_results,
            desc="Rendering report PDFs",
            unit="student",
        ):
            _render_report_pdf(Path(result.report_file))
    return summary
