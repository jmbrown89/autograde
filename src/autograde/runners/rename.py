"""Rename and organize Blackboard bulk submissions"""

import logging
from shutil import copy, rmtree
from pathlib import Path
from typing import List, Optional, Set, Tuple
from zipfile import BadZipFile, ZipFile

from tqdm import tqdm

from ..core.submission import parse_blackboard_txt
from ..core.matcher import NameMatcher


logger = logging.getLogger(__name__)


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

    def rename_all(
        self,
        submission_zip: Path,
        output_dir: Optional[Path] = None,
        reports_dir: Optional[Path] = None,
        cleanup: bool = True,
    ) -> Path:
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
        reports, tmp_reports_dir = self._collect_reports(reports_dir, submission_zip.parent)

        # Find and process txt metadata files
        txt_files = list(tmp_dir.glob("*.txt"))
        logger.info(f"Processing {len(txt_files)} submissions")

        errors: Set[str] = set()

        for txt_file in tqdm(txt_files, desc="Processing submissions"):
            try:
                self._process_submission(
                    txt_file, tmp_dir, output_dir, reports, errors
                )
            except Exception as e:
                logger.error(f"Error processing {txt_file.name}: {e}")
                errors.add(txt_file.name)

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

        return output_dir

    def _process_submission(
        self,
        txt_file: Path,
        submission_dir: Path,
        output_dir: Path,
        reports: List[Path],
        errors: Set[str],
    ) -> None:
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
        # Parse submission metadata
        try:
            metadata = parse_blackboard_txt(txt_file)
        except ValueError as e:
            logger.error(f"Failed to parse {txt_file.name}: {e}")
            errors.add(txt_file.name)
            return

        # Create student directory
        student_dir = output_dir / metadata.name_normalized
        code_dir = student_dir / "code"
        code_dir.mkdir(parents=True, exist_ok=True)

        # Copy metadata txt file
        copy(txt_file, student_dir / txt_file.name)

        # Extract code files
        for filename in metadata.filenames:
            zip_path = submission_dir / filename
            if not zip_path.exists():
                self._log_error(
                    student_dir, f"Submission file not found: {filename}"
                )
                errors.add(metadata.name_normalized)
                continue

            try:
                with ZipFile(zip_path, "r") as fh:
                    fh.extractall(code_dir)
                logger.debug(f"Extracted {filename} to {code_dir}")
            except Exception as e:
                self._log_error(student_dir, f"Failed to extract {filename}: {e}")
                errors.add(metadata.name_normalized)

        # Match and copy report if available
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
            else:
                self._log_error(
                    student_dir,
                    f"No matching report found for {metadata.first_name} {metadata.last_name}",
                )
                errors.add(metadata.name_normalized)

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


def rename_submissions(
    submission_zip: str,
    reports_dir: Optional[str] = None,
    output_dir: Optional[str] = None,
    cleanup: bool = True,
    verbose: bool = False,
) -> str:
    """
    Convenience function for renaming Blackboard bulk submissions.

    Args:
        submission_zip: Path to Blackboard bulk download zip
        reports_dir: Optional path to reports directory
        output_dir: Optional output directory path
        cleanup: Whether to delete temporary extraction
        verbose: Enable verbose logging

    Returns:
        Path to output directory (as string)
    """
    renamer = SubmissionRenamer(verbose=verbose)
    result = renamer.rename_all(
        Path(submission_zip),
        Path(output_dir) if output_dir else None,
        Path(reports_dir) if reports_dir else None,
        cleanup=cleanup,
    )
    return str(result)
