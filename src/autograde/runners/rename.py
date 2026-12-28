"""Rename and organize Blackboard bulk submissions"""

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from shutil import copy, rmtree
from typing import Dict, List, Optional, Set, Tuple, Union
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from tqdm import tqdm

from ..core.matcher import NameMatcher
from ..core.submission import parse_blackboard_txt

logger = logging.getLogger(__name__)


@dataclass
class RenameStudentResult:
    student: str
    status: str
    extracted_files: int
    report_matched: bool
    errors: List[str]
    discarded_attempts: int = 0
    selected_attempt_file: Optional[str] = None
    superseded_attempt_files: List[str] = field(default_factory=list)
    invalid_archives: List[str] = field(default_factory=list)


@dataclass
class RenameSummary:
    output_dir: str
    total_submissions: int
    unique_students: int
    processed_submissions: int
    skipped_existing: int
    superseded_attempts: int
    errored_submissions: int
    report_matches: int
    results: List[RenameStudentResult]


class SubmissionRenamer:
    """
    Rename and organize Blackboard bulk submissions with optional report matching.

    Process:
    1. Extract bulk submission zip
    2. Parse metadata from .txt files
    3. Organize code by student name
    4. Match reports if available
    """

    def __init__(self, verbose: bool = False):
        self.verbose = verbose
        self.matcher = NameMatcher()

    @staticmethod
    def _attempt_sort_key(txt_file: Path) -> Tuple[int, str]:
        marker = "_attempt_"
        name = txt_file.name
        if marker in name:
            suffix = name.split(marker, 1)[1]
            timestamp = suffix.split(".", 1)[0]
            timestamp = timestamp[:19]
            try:
                parsed = datetime.strptime(timestamp, "%Y-%m-%d-%H-%M-%S")
                return (1, parsed.isoformat())
            except ValueError:
                pass
        return (0, name)

    def rename_all(
        self,
        submission_zip: Path,
        output_dir: Optional[Path] = None,
        reports_dir: Optional[Path] = None,
        cleanup: bool = True,
        skip_existing: bool = False,
        limit: Optional[int] = None,
    ) -> RenameSummary:
        """
        Process bulk submissions and organize by student.

        Args:
            submission_zip: Path to Blackboard bulk download zip
            output_dir: Directory to output renamed submissions.
                       Defaults to same parent as zip with "_renamed" suffix
            reports_dir: Optional directory or zip file containing student reports (PDFs)
            cleanup: Remove temporary extraction directory after processing

        Returns:
            Path to output directory containing organized submissions

        Raises:
            BadZipFile: If submission zip is invalid
            FileNotFoundError: If submission zip doesn't exist
        """
        submission_zip = Path(submission_zip)
        if not submission_zip.exists():
            raise FileNotFoundError(f"Submission zip not found: {submission_zip}")

        # Set output directory
        if output_dir is None:
            output_dir = submission_zip.parent / f"{submission_zip.stem}_renamed"
        else:
            output_dir = Path(output_dir)

        # Prepare temporary extraction directory
        tmp_dir = submission_zip.parent / f".{submission_zip.stem}_tmp"
        if tmp_dir.is_dir():
            logger.info(f"Cleaning up existing temporary directory: {tmp_dir}")
            rmtree(tmp_dir)

        logger.info(f"Extracting submissions to temporary directory: {tmp_dir}")
        try:
            with ZipFile(submission_zip, "r") as bulk:
                bulk.extractall(tmp_dir)
        except BadZipFile as e:
            logger.error(f"Unable to extract bulk submission - invalid zip: {e}")
            raise

        # Create output directory
        output_dir.mkdir(exist_ok=True, parents=True)
        logger.info(f"Organizing submissions to: {output_dir}")

        # Load reports if provided
        reports, tmp_reports_dir = self._collect_reports(
            reports_dir, submission_zip.parent
        )

        # Find and process txt metadata files
        txt_files = sorted(tmp_dir.glob("*.txt"))
        if limit is not None:
            txt_files = txt_files[:limit]
        logger.info(f"Processing {len(txt_files)} submissions")

        errors: Set[str] = set()
        results: List[RenameStudentResult] = []
        submissions_by_student: Dict[str, List[Tuple[Path, object]]] = {}

        for txt_file in txt_files:
            try:
                metadata = parse_blackboard_txt(txt_file)
            except ValueError as e:
                logger.error(f"Failed to parse {txt_file.name}: {e}")
                errors.add(txt_file.name)
                results.append(
                    RenameStudentResult(
                        student=txt_file.name,
                        status="error",
                        extracted_files=0,
                        report_matched=False,
                        errors=[str(e)],
                        superseded_attempt_files=[],
                    )
                )
                continue
            submissions_by_student.setdefault(metadata.name_normalized, []).append(
                (txt_file, metadata)
            )

        selected_submissions: List[Tuple[Path, object, int, List[str]]] = []
        superseded_attempts = 0
        for attempts in submissions_by_student.values():
            attempts = sorted(
                attempts,
                key=lambda item: self._attempt_sort_key(item[0]),
            )
            selected_txt, selected_metadata = attempts[-1]
            superseded = [txt.name for txt, _ in attempts[:-1]]
            superseded_attempts += len(superseded)
            selected_submissions.append(
                (selected_txt, selected_metadata, len(superseded), superseded)
            )

        selected_submissions = sorted(
            selected_submissions, key=lambda item: item[0].name
        )

        for txt_file, metadata, discarded_attempts, superseded_files in tqdm(
            selected_submissions, desc="Processing submissions"
        ):
            try:
                result = self._process_submission(
                    txt_file,
                    metadata,
                    tmp_dir,
                    output_dir,
                    reports,
                    errors,
                    skip_existing,
                    discarded_attempts,
                    superseded_files,
                )
                results.append(result)
            except Exception as e:
                logger.error(f"Error processing {txt_file.name}: {e}")
                errors.add(txt_file.name)
                results.append(
                    RenameStudentResult(
                        student=txt_file.name,
                        status="error",
                        extracted_files=0,
                        report_matched=False,
                        errors=[str(e)],
                        superseded_attempt_files=[],
                    )
                )

        # Cleanup
        if cleanup:
            logger.info("Cleaning up temporary directory")
            rmtree(tmp_dir)
            if tmp_reports_dir and tmp_reports_dir.is_dir():
                logger.info("Cleaning up temporary reports directory")
                rmtree(tmp_reports_dir)

        # Report results
        logger.info(f"Processing complete. Output: {output_dir}")
        if errors:
            logger.warning(
                "Processing completed with %d submission errors; "
                "see per-student errors.txt files for details.",
                len(errors),
            )

        summary = self._build_summary(
            output_dir,
            len(txt_files),
            len(submissions_by_student),
            superseded_attempts,
            results,
        )
        self._write_summary(output_dir, summary)
        return summary

    def _process_submission(
        self,
        txt_file: Path,
        metadata,
        submission_dir: Path,
        output_dir: Path,
        reports: List[Path],
        errors: Set[str],
        skip_existing: bool,
        discarded_attempts: int = 0,
        superseded_files: Optional[List[str]] = None,
    ) -> RenameStudentResult:
        """
        Process a single student submission.

        Creates directory structure:
            output_dir/
            ├── FirstName_LastName_(ID)/
            │   ├── code/
            │   │   └── [extracted code files]
            │   ├── report/
            │   │   └── [matching report PDF]
            │   ├── FirstName_LastName_(ID).txt
            │   └── errors.txt (if any)
        """
        # Create student directory
        student_dir = output_dir / metadata.name_normalized
        code_dir = student_dir / "code"

        if skip_existing and student_dir.exists():
            existing_txt_names = {p.name for p in student_dir.glob("*.txt")}
            if txt_file.name in existing_txt_names:
                return RenameStudentResult(
                    student=metadata.name_normalized,
                    status="skipped-existing",
                    extracted_files=0,
                    report_matched=False,
                    errors=[],
                    discarded_attempts=discarded_attempts,
                    selected_attempt_file=txt_file.name,
                    superseded_attempt_files=list(superseded_files or []),
                )

        code_dir.mkdir(parents=True, exist_ok=True)

        # Copy metadata txt file
        copy(txt_file, student_dir / txt_file.name)

        # Extract code files
        extracted_files = 0
        local_errors: List[str] = []
        invalid_archives: List[str] = []
        for filename in metadata.filenames:
            zip_path = submission_dir / filename
            if not zip_path.exists():
                msg = f"Submission file not found: {filename}"
                self._log_error(student_dir, msg)
                local_errors.append(msg)
                errors.add(metadata.name_normalized)
                continue

            try:
                with ZipFile(zip_path, "r") as fh:
                    fh.extractall(code_dir)
                extracted_files += 1
                logger.debug(f"Extracted {filename} to {code_dir}")
            except Exception as e:
                if isinstance(e, (BadZipFile, EOFError, ZlibError)):
                    invalid_archives.append(filename)
                    msg = f"Invalid or corrupt ZIP {filename}: {e}"
                else:
                    msg = f"Failed to extract {filename}: {e}"
                self._log_error(student_dir, msg)
                local_errors.append(msg)
                errors.add(metadata.name_normalized)

        # Match and copy report if available
        report_matched = False
        if reports:
            report_path = self.matcher.find_report(
                metadata.first_name,
                metadata.last_name,
                reports,
                verbose=self.verbose,
            )

            if report_path:
                report_dir = student_dir / "report"
                report_dir.mkdir(exist_ok=True)
                copy(report_path, report_dir / report_path.name)
                logger.debug(f"Matched report: {report_path.name}")
                report_matched = True
            else:
                msg = f"No matching report found for {metadata.first_name} {metadata.last_name}"
                self._log_error(student_dir, msg)
                local_errors.append(msg)
                errors.add(metadata.name_normalized)

        return RenameStudentResult(
            student=metadata.name_normalized,
            status="processed" if not local_errors else "processed-with-errors",
            extracted_files=extracted_files,
            report_matched=report_matched,
            errors=local_errors,
            discarded_attempts=discarded_attempts,
            selected_attempt_file=txt_file.name,
            superseded_attempt_files=list(superseded_files or []),
            invalid_archives=invalid_archives,
        )

    @staticmethod
    def _log_error(student_dir: Path, error_msg: str) -> None:
        """Append error message to student's errors.txt file"""
        error_file = student_dir / "errors.txt"
        with open(error_file, "a+", encoding="utf-8") as f:
            f.write(error_msg + "\n")

    @staticmethod
    def _collect_reports(
        reports_dir: Optional[Path],
        scratch_parent: Path,
    ) -> Tuple[List[Path], Optional[Path]]:
        """Load reports from a directory or extract them from a zip."""
        if not reports_dir:
            return [], None

        reports_path = Path(reports_dir)
        if reports_path.suffix.lower() == ".zip":
            tmp_reports_dir = scratch_parent / f".{reports_path.stem}_reports_tmp"
            if tmp_reports_dir.is_dir():
                rmtree(tmp_reports_dir)

            logger.info(f"Extracting reports from zip: {reports_path}")
            try:
                with ZipFile(reports_path, "r") as report_zip:
                    report_zip.extractall(tmp_reports_dir)
            except BadZipFile as e:
                logger.warning(f"Unable to extract reports zip: {e}")
                return [], None

            reports = list(tmp_reports_dir.rglob("*.pdf"))
            logger.info(f"Found {len(reports)} report files")
            return reports, tmp_reports_dir

        if reports_path.is_dir():
            reports = list(reports_path.rglob("*.pdf"))
            logger.info(f"Found {len(reports)} report files")
            return reports, None

        logger.warning(f"Reports path not found: {reports_path}")
        return [], None

    @staticmethod
    def _build_summary(
        output_dir: Path,
        total_submissions: int,
        unique_students: int,
        superseded_attempts: int,
        results: List[RenameStudentResult],
    ) -> RenameSummary:
        processed = sum(1 for r in results if r.status.startswith("processed"))
        skipped = sum(1 for r in results if r.status == "skipped-existing")
        errored = sum(1 for r in results if r.status == "error")
        report_matches = sum(1 for r in results if r.report_matched)

        return RenameSummary(
            output_dir=str(output_dir),
            total_submissions=total_submissions,
            unique_students=unique_students,
            processed_submissions=processed,
            skipped_existing=skipped,
            superseded_attempts=superseded_attempts,
            errored_submissions=errored,
            report_matches=report_matches,
            results=results,
        )

    @staticmethod
    def _write_summary(output_dir: Path, summary: RenameSummary) -> None:
        payload = {
            "output_dir": summary.output_dir,
            "total_submissions": summary.total_submissions,
            "unique_students": summary.unique_students,
            "processed_submissions": summary.processed_submissions,
            "skipped_existing": summary.skipped_existing,
            "superseded_attempts": summary.superseded_attempts,
            "errored_submissions": summary.errored_submissions,
            "report_matches": summary.report_matches,
            "results": [asdict(result) for result in summary.results],
        }
        out_file = output_dir / "rename_summary.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)


def rename_submissions(
    submission_zip: str,
    reports_dir: Optional[str] = None,
    output_dir: Optional[str] = None,
    cleanup: bool = True,
    verbose: bool = False,
    skip_existing: bool = False,
    limit: Optional[int] = None,
    return_summary: bool = False,
) -> Union[str, RenameSummary]:
    """
    Convenience function for renaming Blackboard bulk submissions.

    Args:
        submission_zip: Path to Blackboard bulk download zip
        reports_dir: Optional path to reports directory
        output_dir: Optional output directory path
        cleanup: Whether to delete temporary extraction
        verbose: Enable verbose logging

    Returns:
        Path to output directory (as string), or RenameSummary when return_summary=True
    """
    renamer = SubmissionRenamer(verbose=verbose)
    summary = renamer.rename_all(
        Path(submission_zip),
        Path(output_dir) if output_dir else None,
        Path(reports_dir) if reports_dir else None,
        cleanup=cleanup,
        skip_existing=skip_existing,
        limit=limit,
    )
    if return_summary:
        return summary
    return summary.output_dir
