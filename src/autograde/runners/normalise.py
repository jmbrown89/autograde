"""Normalize extracted submission directory structures."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from shutil import move, rmtree
from typing import Dict, List, Optional, Set, Tuple
from zipfile import ZipFile

from tqdm import tqdm

logger = logging.getLogger(__name__)

_NOISE_DIRS: Set[str] = {"__MACOSX"}
_NOISE_FILES: Set[str] = {".DS_Store"}
_STRUCTURE_MATCH_RATIO = 0.5
_DEFAULT_REQUIRED_ROOT_PATTERNS: List[str] = ["*.sln", "*.slnx"]


@dataclass
class StudentNormaliseResult:
    student: str
    flattened: bool
    removed_noise: int
    moved_items: int
    conflict_items: int
    chosen_root: str
    status: str
    wrapper_depth: int = 0


@dataclass
class NormaliseSummary:
    submissions_dir: str
    starter_zip: Optional[str]
    dry_run: bool
    total_students: int
    flattened_students: int
    unchanged_students: int
    errored_students: int
    results: List[StudentNormaliseResult]


class SubmissionNormaliser:
    """Normalize per-student code directories into a consistent root layout."""

    def __init__(
        self,
        starter_zip: Optional[Path] = None,
        dry_run: bool = False,
        expected_root_entries: Optional[Set[str]] = None,
        required_root_patterns: Optional[List[str]] = None,
    ):
        self.starter_zip = Path(starter_zip) if starter_zip else None
        self.dry_run = dry_run
        if expected_root_entries is None:
            self.expected_root_entries = self._load_expected_root_entries()
        else:
            self.expected_root_entries = {
                entry
                for entry in expected_root_entries
                if entry not in _NOISE_DIRS and entry not in _NOISE_FILES
            }
        self.required_root_patterns = (
            required_root_patterns
            if required_root_patterns is not None
            else list(_DEFAULT_REQUIRED_ROOT_PATTERNS)
        )

    def normalise(self, submissions_dir: Path) -> NormaliseSummary:
        return self.normalise_selected(
            submissions_dir=submissions_dir, only_students=None
        )

    def normalise_selected(
        self,
        submissions_dir: Path,
        only_students: Optional[Set[str]],
        limit: Optional[int] = None,
    ) -> NormaliseSummary:
        submissions_dir = Path(submissions_dir)
        if not submissions_dir.exists() or not submissions_dir.is_dir():
            raise FileNotFoundError(
                f"Submissions directory not found: {submissions_dir}"
            )

        student_dirs = sorted(
            [
                p
                for p in submissions_dir.iterdir()
                if p.is_dir() and not p.name.startswith(".")
            ]
        )
        if only_students is not None:
            student_dirs = [p for p in student_dirs if p.name in only_students]
        if limit is not None:
            student_dirs = student_dirs[:limit]
        results: List[StudentNormaliseResult] = []

        for student_dir in tqdm(student_dirs, desc="Normalising submissions"):
            result = self._normalise_student(student_dir)
            results.append(result)

        flattened = sum(1 for r in results if r.flattened)
        errored = sum(1 for r in results if r.status == "error")
        unchanged = len(results) - flattened - errored

        summary = NormaliseSummary(
            submissions_dir=str(submissions_dir),
            starter_zip=str(self.starter_zip) if self.starter_zip else None,
            dry_run=self.dry_run,
            total_students=len(results),
            flattened_students=flattened,
            unchanged_students=unchanged,
            errored_students=errored,
            results=results,
        )

        self._write_summary(submissions_dir, summary)
        return summary

    def _normalise_student(self, student_dir: Path) -> StudentNormaliseResult:
        code_dir = student_dir / "code"
        if not code_dir.exists() or not code_dir.is_dir():
            return StudentNormaliseResult(
                student=student_dir.name,
                flattened=False,
                removed_noise=0,
                moved_items=0,
                conflict_items=0,
                chosen_root="",
                status="missing-code-dir",
            )

        removed_noise = self._remove_noise(code_dir)

        chosen_root = self._choose_project_root(code_dir)
        if not self._passes_structure_checks(chosen_root):
            return StudentNormaliseResult(
                student=student_dir.name,
                flattened=False,
                removed_noise=removed_noise,
                moved_items=0,
                conflict_items=0,
                chosen_root=str(chosen_root.relative_to(code_dir)),
                status="structure-mismatch",
                wrapper_depth=self._nested_project_depth(code_dir),
            )

        if chosen_root == code_dir:
            return StudentNormaliseResult(
                student=student_dir.name,
                flattened=False,
                removed_noise=removed_noise,
                moved_items=0,
                conflict_items=0,
                chosen_root=str(chosen_root.relative_to(code_dir)),
                status="unchanged",
            )

        try:
            moved_items, conflict_items = self._flatten_root(code_dir, chosen_root)
            return StudentNormaliseResult(
                student=student_dir.name,
                flattened=moved_items > 0,
                removed_noise=removed_noise,
                moved_items=moved_items,
                conflict_items=conflict_items,
                chosen_root=str(chosen_root.relative_to(code_dir)),
                status="flattened",
                wrapper_depth=self._depth(code_dir, chosen_root),
            )
        except Exception as e:
            logger.warning("Failed to normalise %s: %s", student_dir.name, e)
            return StudentNormaliseResult(
                student=student_dir.name,
                flattened=False,
                removed_noise=removed_noise,
                moved_items=0,
                conflict_items=0,
                chosen_root=str(chosen_root.relative_to(code_dir)),
                status="error",
                wrapper_depth=self._depth(code_dir, chosen_root),
            )

    def _nested_project_depth(self, code_dir: Path) -> int:
        """Diagnose extra wrappers beyond the root search limit without moving files."""
        root = code_dir
        while True:
            try:
                entries = self._root_entries(root)
            except OSError:
                return 0
            if len(entries) != 1 or entries[0].is_symlink() or not entries[0].is_dir():
                return 0
            root = entries[0]
            if self._passes_structure_checks(root):
                return self._depth(code_dir, root)

    def _load_expected_root_entries(self) -> Set[str]:
        if not self.starter_zip:
            return set()
        if not self.starter_zip.exists():
            logger.warning("Starter zip not found: %s", self.starter_zip)
            return set()

        expected: Set[str] = set()
        with ZipFile(self.starter_zip, "r") as zf:
            for name in zf.namelist():
                path = Path(name)
                if len(path.parts) >= 2:
                    expected.add(path.parts[1])

        expected.difference_update(_NOISE_DIRS)
        expected.difference_update(_NOISE_FILES)
        return expected

    def _remove_noise(self, code_dir: Path) -> int:
        removed = 0

        for noise_dir_name in _NOISE_DIRS:
            for noise_dir in code_dir.rglob(noise_dir_name):
                if noise_dir.is_dir():
                    removed += 1
                    if not self.dry_run:
                        rmtree(noise_dir, ignore_errors=True)

        for noise_file_name in _NOISE_FILES:
            for noise_file in code_dir.rglob(noise_file_name):
                if noise_file.is_file():
                    removed += 1
                    if not self.dry_run:
                        noise_file.unlink(missing_ok=True)

        return removed

    @staticmethod
    def _root_entries(code_dir: Path) -> List[Path]:
        return [
            p
            for p in code_dir.iterdir()
            if p.name not in _NOISE_DIRS and p.name not in _NOISE_FILES
        ]

    def _choose_project_root(self, code_dir: Path) -> Path:
        top_level_entries = self._root_entries(code_dir)
        top_level_dirs = [p for p in top_level_entries if p.is_dir()]
        top_level_files = [p for p in top_level_entries if p.is_file()]

        # Common case without starter expectations: unwrap one wrapper directory.
        if (
            len(top_level_dirs) == 1
            and not top_level_files
            and not self.expected_root_entries
        ):
            return top_level_dirs[0]

        if not self.expected_root_entries:
            return code_dir

        candidates = [code_dir]
        for dir_path in code_dir.rglob("*"):
            if dir_path.is_dir() and self._depth(code_dir, dir_path) <= 3:
                candidates.append(dir_path)

        best = code_dir
        best_score = self._score_root_candidate(code_dir)
        for candidate in candidates:
            score = self._score_root_candidate(candidate)
            if score > best_score:
                best = candidate
                best_score = score

        return best

    def _score_root_candidate(self, candidate: Path) -> int:
        try:
            entries = {p.name for p in candidate.iterdir()}
        except OSError:
            return -1

        entries.difference_update(_NOISE_DIRS)
        entries.difference_update(_NOISE_FILES)

        score = len(entries.intersection(self.expected_root_entries))

        # Bias toward candidates that contain key files from the starter root.
        for marker in ("Leaderboard.slnx", "Directory.Build.props", "README.md"):
            if marker in entries:
                score += 2

        return score

    def _passes_structure_checks(self, candidate: Path) -> bool:
        return self._matches_expected_structure(candidate) and self._has_solution_file(
            candidate
        )

    def _matches_expected_structure(self, candidate: Path) -> bool:
        if not self.expected_root_entries:
            return True

        try:
            entries = {p.name for p in candidate.iterdir()}
        except OSError:
            return False

        entries.difference_update(_NOISE_DIRS)
        entries.difference_update(_NOISE_FILES)

        match_count = len(entries.intersection(self.expected_root_entries))
        required_matches = max(
            1, int(len(self.expected_root_entries) * _STRUCTURE_MATCH_RATIO)
        )
        return match_count >= required_matches

    def _has_solution_file(self, candidate: Path) -> bool:
        if not self.required_root_patterns:
            return True
        return any(
            any(candidate.glob(pattern)) for pattern in self.required_root_patterns
        )

    def _flatten_root(self, code_dir: Path, chosen_root: Path) -> Tuple[int, int]:
        moved_items = 0
        conflict_items = 0

        for child in chosen_root.iterdir():
            destination = code_dir / child.name
            if destination.exists():
                conflict_items += 1
                continue

            moved_items += 1
            if not self.dry_run:
                move(str(child), str(destination))

        if not self.dry_run:
            self._cleanup_empty_parents(chosen_root, stop_at=code_dir)

        return moved_items, conflict_items

    @staticmethod
    def _cleanup_empty_parents(path: Path, stop_at: Path) -> None:
        current = path
        while current != stop_at:
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent

    @staticmethod
    def _depth(root: Path, candidate: Path) -> int:
        return len(candidate.relative_to(root).parts)

    def _write_summary(self, submissions_dir: Path, summary: NormaliseSummary) -> None:
        payload: Dict[str, object] = {
            "submissions_dir": summary.submissions_dir,
            "starter_zip": summary.starter_zip,
            "dry_run": summary.dry_run,
            "total_students": summary.total_students,
            "flattened_students": summary.flattened_students,
            "unchanged_students": summary.unchanged_students,
            "errored_students": summary.errored_students,
            "results": [asdict(result) for result in summary.results],
        }

        output_file = submissions_dir / "normalise_summary.json"
        if self.dry_run:
            output_file = submissions_dir / "normalise_summary.dryrun.json"

        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)


def normalise_submissions(
    submissions_dir: str,
    starter_zip: Optional[str] = None,
    dry_run: bool = False,
    only_students: Optional[Set[str]] = None,
    limit: Optional[int] = None,
    expected_root_entries: Optional[Set[str]] = None,
    required_root_patterns: Optional[List[str]] = None,
) -> NormaliseSummary:
    normaliser = SubmissionNormaliser(
        starter_zip=Path(starter_zip) if starter_zip else None,
        dry_run=dry_run,
        expected_root_entries=expected_root_entries,
        required_root_patterns=required_root_patterns,
    )
    return normaliser.normalise_selected(
        submissions_dir=Path(submissions_dir),
        only_students=only_students,
        limit=limit,
    )
