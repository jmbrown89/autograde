"""Unit tests for autograde core modules"""

import pytest
from pathlib import Path
from tempfile import TemporaryDirectory

# Import modules to test
import sys
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from autograde.core.submission import SubmissionMetadata, parse_blackboard_txt
from autograde.core.matcher import NameMatcher


class TestSubmissionMetadata:
    """Tests for SubmissionMetadata class"""

    def test_name_normalization(self):
        """Test that names are correctly normalized (spaces to underscores)"""
        meta = SubmissionMetadata(
            student_id="12345",
            name="John Smith (12345)",
            date_submitted="Wed, 25 Mar 2026",
            filenames=["file.zip"],
        )
        assert meta.name_normalized == "John_Smith_(12345)"

    def test_first_name_extraction(self):
        """Test extraction of first name"""
        meta = SubmissionMetadata(
            student_id="12345",
            name="Aaron Kennedy (30055630)",
            date_submitted="Wed, 25 Mar 2026",
            filenames=["file.zip"],
        )
        assert meta.first_name == "Aaron"

    def test_last_name_extraction(self):
        """Test extraction of last name"""
        meta = SubmissionMetadata(
            student_id="30055630",
            name="Aaron Kennedy (30055630)",
            date_submitted="Wed, 25 Mar 2026",
            filenames=["file.zip"],
        )
        assert meta.last_name == "Kennedy"


class TestNameMatcher:
    """Tests for NameMatcher class"""

    def setup_method(self):
        """Setup test fixtures"""
        self.matcher = NameMatcher()

    def test_exact_match_format1_underscore(self):
        """Test exact match with underscore format"""
        with TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            # Create test pdf files
            (tmpdir / "John_Smith.pdf").touch()
            (tmpdir / "other.pdf").touch()

            reports = list(tmpdir.glob("*.pdf"))
            result = self.matcher.find_report("John", "Smith", reports)
            assert result is not None
            assert result.name == "John_Smith.pdf"

    def test_exact_match_format2_space(self):
        """Test exact match with space format"""
        with TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            (tmpdir / "John Smith.pdf").touch()

            reports = list(tmpdir.glob("*.pdf"))
            result = self.matcher.find_report("John", "Smith", reports)
            assert result is not None
            assert result.name == "John Smith.pdf"

    def test_exact_match_case_insensitive(self):
        """Test that matching is case-insensitive"""
        with TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            (tmpdir / "JOHN_SMITH.pdf").touch()

            reports = list(tmpdir.glob("*.pdf"))
            result = self.matcher.find_report("john", "smith", reports)
            assert result is not None
            assert result.name == "JOHN_SMITH.pdf"

    def test_exact_match_id_prefix_format(self):
        """Test format: ID - FirstName LastName"""
        with TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            (tmpdir / "12345 - John Smith.pdf").touch()

            reports = list(tmpdir.glob("*.pdf"))
            result = self.matcher.find_report("John", "Smith", reports)
            assert result is not None
            assert result.name == "12345 - John Smith.pdf"

    def test_no_match_returns_none(self):
        """Test that no match returns None"""
        with TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            (tmpdir / "Alice_Bob.pdf").touch()

            reports = list(tmpdir.glob("*.pdf"))
            result = self.matcher.find_report("John", "Smith", reports)
            assert result is None

    def test_multiple_matches_returns_first(self):
        """Test that multiple matches returns first one"""
        with TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            (tmpdir / "John_Smith.pdf").touch()
            (tmpdir / "John Smith other.pdf").touch()

            reports = list(tmpdir.glob("*.pdf"))
            result = self.matcher.find_report("John", "Smith", reports)
            assert result is not None
            # Should find one of them

    def test_skip_non_pdf_files(self):
        """Test that non-PDF files are skipped"""
        with TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            (tmpdir / "John_Smith.txt").touch()
            (tmpdir / "John_Smith.doc").touch()

            reports = list(tmpdir.glob("*"))
            result = self.matcher.find_report("John", "Smith", reports)
            assert result is None

    def test_parse_pdf_metadata_standard_format(self):
        """Test parsing PDF metadata in standard format"""
        pdf = Path("12345 - John Smith Report.pdf")
        first, last = NameMatcher.parse_pdf_metadata(pdf)
        assert first == "John"
        assert last == "Smith"

    def test_parse_pdf_metadata_underscore_format(self):
        """Test parsing PDF metadata with underscores"""
        pdf = Path("John_Smith_Report.pdf")
        first, last = NameMatcher.parse_pdf_metadata(pdf)
        assert first == "John"
        assert last == "Smith"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
