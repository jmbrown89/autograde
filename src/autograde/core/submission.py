"""Submission metadata parsing and handling"""

from pathlib import Path
from collections import defaultdict
from typing import Dict, List, Optional


class SubmissionMetadata:
    """Represents a single student's submission metadata from Blackboard"""

    KEYS = ["Name", "Date Submitted", "Filename"]

    def __init__(
        self,
        student_id: str,
        name: str,
        date_submitted: str,
        filenames: List[str],
    ):
        self.student_id = student_id
        self.name = name
        self.date_submitted = date_submitted
        self.filenames = filenames
        self.name_normalized = self._normalize_name(name)

    @staticmethod
    def _normalize_name(name: str) -> str:
        """Replace spaces with underscores for directory names"""
        return name.replace(" ", "_")

    @property
    def first_name(self) -> str:
        """Extract first name from original format 'FirstName LastName (ID)'"""
        return self.name.split()[0]

    @property
    def last_name(self) -> str:
        """Extract last name from original format 'FirstName LastName (ID)'"""
        parts = self.name.split()
        if len(parts) >= 2:
            return parts[1]
        return ""

    def __repr__(self) -> str:
        return f"SubmissionMetadata({self.name}, {self.student_id})"


def parse_blackboard_txt(txt_file: Path) -> SubmissionMetadata:
    """
    Parse a Blackboard submission metadata txt file.

    Expected format:
        Name: FirstName LastName (StudentID)
        Date Submitted: Wednesday, 25 March 2026 16:07:56 o'clock GMT
        Filename: ...
        Filename: ...

    Args:
        txt_file: Path to the .txt file from Blackboard

    Returns:
        SubmissionMetadata object

    Raises:
        ValueError: If required fields are missing or file format is invalid
    """
    txt_file = Path(txt_file)
    student_data = defaultdict(list)

    # Extract student ID from filename (format: "Assignment_StudentID_timestamp.txt")
    try:
        student_id = txt_file.name.split("_")[1]
    except IndexError:
        raise ValueError(
            f"Invalid txt filename format: {txt_file.name}. Expected: Assignment_StudentID_*.txt"
        )

    # Parse key-value pairs from file
    with open(txt_file, "r", encoding="utf-8") as f:
        for line in f.readlines():
            line = line.strip()
            if ": " not in line:
                continue

            key, value = line.split(": ", 1)
            key = key.strip()

            if key not in SubmissionMetadata.KEYS:
                continue

            if key == "Filename":
                student_data[key].append(value)
            else:
                student_data[key].append(value)

    # Extract and validate required fields
    try:
        name = student_data["Name"][0]
        date = student_data["Date Submitted"][0]
        filenames = student_data["Filename"]
    except (KeyError, IndexError) as e:
        raise ValueError(f"Missing required fields in {txt_file.name}: {e}")

    if not filenames:
        raise ValueError(f"No filenames found in {txt_file.name}")

    return SubmissionMetadata(
        student_id=student_id,
        name=name,
        date_submitted=date,
        filenames=filenames,
    )
