"""Student name and report matching utilities"""

import logging
from difflib import SequenceMatcher
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union


logger = logging.getLogger(__name__)

PathLike = Union[str, Path]


class NameMatcher:
    """
    Flexible matcher for student names and report PDFs.

    Handles:
    - Case-insensitive matching
    - Multiple PDF naming conventions
    - Partial name matching (handles middle names)
    - Similarity scoring for fuzzy matching
    """

    def __init__(self, threshold: float = 0.85):
        """
        Initialize matcher.

        Args:
            threshold: Similarity threshold (0-1) for fuzzy matching
        """
        self.threshold = threshold

    def find_report(
        self,
        first_name: str,
        last_name: str,
        report_files: Sequence[Path],
        verbose: bool = False,
    ) -> Optional[Path]:
        """
        Find the best matching report for a student.

        Tries multiple matching strategies:
        1. Exact match (case-insensitive)
        2. Fuzzy match with similarity threshold

        Args:
            first_name: Student first name
            last_name: Student last name
            report_files: List of PDF paths to search
            verbose: Log matching attempts

        Returns:
            Path to matching report, or None if no match found
        """
        if verbose:
            logger.debug(f"Searching for report: {first_name} {last_name}")

        candidates: List[Path] = []

        # Strategy 1: Try exact name matching (case-insensitive)
        exact_matches = self._exact_match(first_name, last_name, report_files)
        if exact_matches:
            if verbose:
                logger.debug(f"Found {len(exact_matches)} exact matches")
            candidates.extend(exact_matches)

        # Strategy 2: Try fuzzy matching if no exact matches
        if not candidates:
            fuzzy_matches = self._fuzzy_match(first_name, last_name, report_files)
            candidates.extend(fuzzy_matches)

        # Return best match or None
        if len(candidates) == 1:
            return candidates[0]
        elif len(candidates) > 1:
            if verbose:
                logger.warning(
                    f"Multiple candidates found for {first_name} {last_name}: "
                    f"{[c.name for c in candidates]}"
                )
            return sorted(candidates, key=lambda p: p.name.lower())[0]
        else:
            if verbose:
                logger.warning(
                    f"No report found for {first_name} {last_name}"
                )
            return None

    def _exact_match(
        self, first_name: str, last_name: str, report_files: Sequence[Path]
    ) -> List[Path]:
        """Exact match (case-insensitive) against report filenames"""
        matches: List[Path] = []
        first_lower = first_name.lower()
        last_lower = last_name.lower()

        for pdf in report_files:
            # Skip non-PDFs
            if pdf.suffix.lower() != ".pdf":
                continue

            filename_lower = pdf.stem.lower()  # stem excludes extension

            # Try various common filename formats
            # Format 1: "FirstName_LastName"
            if f"{first_lower}_{last_lower}" in filename_lower:
                matches.append(pdf)
                continue

            # Format 2: "FirstName LastName"
            if f"{first_lower} {last_lower}" in filename_lower:
                matches.append(pdf)
                continue

            # Format 3: "LastName_FirstName"
            if f"{last_lower}_{first_lower}" in filename_lower:
                matches.append(pdf)
                continue

            # Format 4: "LastName, FirstName"
            if f"{last_lower}, {first_lower}" in filename_lower:
                matches.append(pdf)
                continue

            # Format 5: "ID - FirstName LastName" (original Blackboard format)
            try:
                parts = pdf.stem.split(" - ", 1)
                if len(parts) == 2:
                    # Second part should contain name
                    name_part = parts[1].lower()
                    name_words = name_part.split()
                    # Check if first two words match
                    if (
                        len(name_words) >= 2
                        and first_lower == name_words[0]
                        and last_lower == name_words[1]
                    ):
                        matches.append(pdf)
                        continue
            except (IndexError, ValueError):
                pass

        return matches

    def _fuzzy_match(
        self, first_name: str, last_name: str, report_files: Sequence[Path]
    ) -> List[Path]:
        """Fuzzy match using sequence similarity"""
        matches: List[Tuple[Path, float]] = []
        search_name = f"{first_name} {last_name}".lower()

        for pdf in report_files:
            if pdf.suffix.lower() != ".pdf":
                continue

            filename = pdf.stem.lower()

            # Calculate similarity score
            ratio = SequenceMatcher(None, search_name, filename).ratio()

            if ratio >= self.threshold:
                matches.append((pdf, ratio))

        # Sort by similarity and return just the paths
        matches.sort(key=lambda x: x[1], reverse=True)
        return [m[0] for m in matches]

    @staticmethod
    def parse_pdf_metadata(pdf_path: PathLike) -> Tuple[Optional[str], Optional[str]]:
        """
        Attempt to extract student name from PDF filename.

        Returns:
            Tuple of (first_name, last_name) or (None, None) if parsing fails
        """
        filename = Path(pdf_path).stem

        # Try format: "StudentID - FirstName LastName Suffix"
        try:
            if " - " in filename:
                parts = filename.split(" - ", 1)
                if len(parts) == 2:
                    name_part = parts[1]
                    words = name_part.split()
                    if len(words) >= 2:
                        return words[0], words[1]
        except (IndexError, ValueError):
            pass

        # Try format: "FirstName_LastName" or "FirstName LastName"
        words = filename.replace("_", " ").split()
        if len(words) >= 2:
            return words[0], words[1]

        return None, None
