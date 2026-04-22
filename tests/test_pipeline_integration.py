"""Integration tests for rename/normalise/run pipeline using fake bulk submissions."""

import csv
import json
import sys
from pathlib import Path
from zipfile import ZipFile

from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from autograde.cli import cli
from autograde.runners.diff import diff_submissions
from autograde.runners.mark import generate_feedback_from_marking
from autograde.runners.mark import prepare_marking_inputs
from autograde.runners.mark import score_marking_inputs_locally
from autograde.runners.normalise import normalise_submissions
from autograde.runners.rename import rename_submissions
from autograde.runners.report import build_report
from autograde.runners.student_report import write_student_pipeline_report


def _write_zip(zip_path: Path, files: dict[str, str]) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(zip_path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)


def _build_fake_blackboard_dataset(base_dir: Path) -> dict[str, Path]:
    """Create a tiny but realistic Blackboard-like dataset for tests."""
    data_dir = base_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    # Starter zip used by normalise to score root candidates.
    starter_zip = data_dir / "CMP1140-LeaderboardStarter-master.zip"
    _write_zip(
        starter_zip,
        {
            "CMP1140-LeaderboardStarter-master/Directory.Build.props": "<Project />",
            "CMP1140-LeaderboardStarter-master/Leaderboard.slnx": "solution",
            "CMP1140-LeaderboardStarter-master/Leaderboard.App/Program.cs": "class Program {}",
            "CMP1140-LeaderboardStarter-master/Leaderboard.Core/Player.cs": "class Player {}",
            "CMP1140-LeaderboardStarter-master/README.md": "starter",
        },
    )

    # Student submission zips that will be referenced inside the bulk zip txt files.
    sub1_name = (
        "Assessment Item 1 Supporting Documentation Upload (Code)_11111111_attempt_"
        "2026-03-25-10-00-00_submissionA.zip"
    )
    sub2_name = (
        "Assessment Item 1 Supporting Documentation Upload (Code)_22222222_attempt_"
        "2026-03-25-10-05-00_submissionB.zip"
    )

    # Student 1 has a wrapper dir + macOS metadata noise to be cleaned.
    sub1_zip = data_dir / sub1_name
    _write_zip(
        sub1_zip,
        {
            "cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master/Leaderboard.slnx": "solution",
            "cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master/Directory.Build.props": "<Project />",
            "cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master/Leaderboard.App/Program.cs": "class ProgramA {}",
            "cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master/Leaderboard.Core/Player.cs": "class PlayerA {}",
            "__MACOSX/cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master/._Leaderboard.slnx": "",
            "cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master/.DS_Store": "",
        },
    )

    # Student 2 has a different wrapper directory name.
    sub2_zip = data_dir / sub2_name
    _write_zip(
        sub2_zip,
        {
            "My Assignment Folder/Leaderboard.slnx": "solution",
            "My Assignment Folder/Directory.Build.props": "<Project />",
            "My Assignment Folder/Leaderboard.App/Program.cs": "class ProgramB {}",
            "My Assignment Folder/Leaderboard.Core/Player.cs": "class PlayerB {}",
        },
    )

    # Blackboard metadata txt files included in bulk zip.
    txt1_name = (
        "Assessment Item 1 Supporting Documentation Upload (Code)_11111111_attempt_"
        "2026-03-25-10-00-00.txt"
    )
    txt2_name = (
        "Assessment Item 1 Supporting Documentation Upload (Code)_22222222_attempt_"
        "2026-03-25-10-05-00.txt"
    )

    txt1_content = (
        "Name: John Smith (11111111)\n"
        "Date Submitted: Wednesday, 25 March 2026 10:00:00 o'clock GMT\n"
        f"Filename: {sub1_name}\n"
    )
    txt2_content = (
        "Name: Jane Doe (22222222)\n"
        "Date Submitted: Wednesday, 25 March 2026 10:05:00 o'clock GMT\n"
        f"Filename: {sub2_name}\n"
    )

    bulk_zip = data_dir / "code.zip"
    _write_zip(
        bulk_zip,
        {
            txt1_name: txt1_content,
            txt2_name: txt2_content,
            sub1_name: sub1_zip.read_bytes().decode("latin1"),
            sub2_name: sub2_zip.read_bytes().decode("latin1"),
        },
    )

    # Rebuild bulk zip with proper binary copies for nested zips.
    with ZipFile(bulk_zip, "w") as zf:
        zf.writestr(txt1_name, txt1_content)
        zf.writestr(txt2_name, txt2_content)
        zf.write(sub1_zip, arcname=sub1_name)
        zf.write(sub2_zip, arcname=sub2_name)

    reports_zip = data_dir / "reports.zip"
    _write_zip(
        reports_zip,
        {
            "278000001 - John Smith Report.pdf": "pdf-john",
            "278000002 - Jane Doe Report.pdf": "pdf-jane",
        },
    )

    output_dir = data_dir / "code_renamed"

    return {
        "data_dir": data_dir,
        "bulk_zip": bulk_zip,
        "reports_zip": reports_zip,
        "starter_zip": starter_zip,
        "output_dir": output_dir,
    }


def test_rename_then_normalise_pipeline(tmp_path: Path) -> None:
    dataset = _build_fake_blackboard_dataset(tmp_path)

    rename_summary = rename_submissions(
        submission_zip=str(dataset["bulk_zip"]),
        reports_dir=str(dataset["reports_zip"]),
        output_dir=str(dataset["output_dir"]),
        return_summary=True,
    )

    assert rename_summary.total_submissions == 2
    assert rename_summary.processed_submissions == 2
    assert rename_summary.skipped_existing == 0

    student_1_code = dataset["output_dir"] / "John_Smith_(11111111)" / "code"
    student_2_code = dataset["output_dir"] / "Jane_Doe_(22222222)" / "code"

    assert (
        student_1_code
        / "cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master"
    ).is_dir()
    assert (student_2_code / "My Assignment Folder").is_dir()

    normalise_summary = normalise_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
    )

    assert normalise_summary.total_students == 2
    assert normalise_summary.flattened_students == 2
    assert normalise_summary.errored_students == 0

    # Wrapper dirs flattened into code root.
    assert (student_1_code / "Leaderboard.slnx").is_file()
    assert (student_1_code / "Directory.Build.props").is_file()
    assert not (
        student_1_code
        / "cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master"
    ).exists()

    assert (student_2_code / "Leaderboard.slnx").is_file()
    assert (student_2_code / "Directory.Build.props").is_file()
    assert not (student_2_code / "My Assignment Folder").exists()

    # Noise removed during normalise.
    assert not (student_1_code / "__MACOSX").exists()
    assert not (student_1_code / ".DS_Store").exists()


def test_run_command_incremental_default_skips_existing(tmp_path: Path) -> None:
    dataset = _build_fake_blackboard_dataset(tmp_path)
    runner = CliRunner()

    args = [
        "run",
        "-c",
        str(dataset["bulk_zip"]),
        "-r",
        str(dataset["reports_zip"]),
        "-o",
        str(dataset["output_dir"]),
        "-s",
        str(dataset["starter_zip"]),
        "--dry-run",
    ]

    first = runner.invoke(cli, args)
    assert first.exit_code == 0, first.output

    second = runner.invoke(cli, args)
    assert second.exit_code == 0, second.output

    audit_latest = dataset["output_dir"] / ".autograde" / "audit" / "latest.json"
    assert audit_latest.is_file()

    payload = json.loads(audit_latest.read_text(encoding="utf-8"))
    rename_step = next(step for step in payload["steps"] if step["name"] == "rename")

    # On second run with same dataset and no --force, all should be skipped.
    assert rename_step["details"]["processed_submissions"] == 0
    assert rename_step["details"]["skipped_existing"] == 2


def test_run_command_force_reprocesses_all(tmp_path: Path) -> None:
    dataset = _build_fake_blackboard_dataset(tmp_path)
    runner = CliRunner()

    base_args = [
        "run",
        "-c",
        str(dataset["bulk_zip"]),
        "-r",
        str(dataset["reports_zip"]),
        "-o",
        str(dataset["output_dir"]),
        "-s",
        str(dataset["starter_zip"]),
        "--dry-run",
    ]

    first = runner.invoke(cli, base_args)
    assert first.exit_code == 0, first.output

    forced = runner.invoke(cli, base_args + ["--force"])
    assert forced.exit_code == 0, forced.output

    audit_latest = dataset["output_dir"] / ".autograde" / "audit" / "latest.json"
    payload = json.loads(audit_latest.read_text(encoding="utf-8"))
    rename_step = next(step for step in payload["steps"] if step["name"] == "rename")

    assert rename_step["details"]["processed_submissions"] == 2
    assert rename_step["details"]["skipped_existing"] == 0


def test_rename_keeps_latest_attempt_and_flags_discarded_attempts(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    old_zip_name = (
        "Assessment Item 1 Supporting Documentation Upload (Code)_11111111_attempt_"
        "2026-03-24-10-00-00_old.zip"
    )
    new_zip_name = (
        "Assessment Item 1 Supporting Documentation Upload (Code)_11111111_attempt_"
        "2026-03-25-10-00-00_new.zip"
    )

    old_zip = data_dir / old_zip_name
    new_zip = data_dir / new_zip_name
    _write_zip(old_zip, {"Submission/Leaderboard.App/Program.cs": "class ProgramOld {}\n"})
    _write_zip(new_zip, {"Submission/Leaderboard.App/Program.cs": "class ProgramNew {}\n"})

    old_txt_name = (
        "Assessment Item 1 Supporting Documentation Upload (Code)_11111111_attempt_"
        "2026-03-24-10-00-00.txt"
    )
    new_txt_name = (
        "Assessment Item 1 Supporting Documentation Upload (Code)_11111111_attempt_"
        "2026-03-25-10-00-00.txt"
    )
    old_txt = (
        "Name: John Smith (11111111)\n"
        "Date Submitted: Tuesday, 24 March 2026 10:00:00 o'clock GMT\n"
        f"Filename: {old_zip_name}\n"
    )
    new_txt = (
        "Name: John Smith (11111111)\n"
        "Date Submitted: Wednesday, 25 March 2026 10:00:00 o'clock GMT\n"
        f"Filename: {new_zip_name}\n"
    )

    bulk_zip = data_dir / "code.zip"
    with ZipFile(bulk_zip, "w") as zf:
        zf.writestr(old_txt_name, old_txt)
        zf.writestr(new_txt_name, new_txt)
        zf.write(old_zip, arcname=old_zip_name)
        zf.write(new_zip, arcname=new_zip_name)

    output_dir = data_dir / "code_renamed"
    summary = rename_submissions(
        submission_zip=str(bulk_zip),
        output_dir=str(output_dir),
        return_summary=True,
    )

    assert summary.total_submissions == 2
    assert summary.unique_students == 1
    assert summary.processed_submissions == 1
    assert summary.superseded_attempts == 1
    assert len(summary.results) == 1
    assert summary.results[0].discarded_attempts == 1
    assert summary.results[0].selected_attempt_file == new_txt_name
    assert summary.results[0].superseded_attempt_files == [old_txt_name]

    student_dir = output_dir / "John_Smith_(11111111)"
    assert (student_dir / new_txt_name).is_file()
    assert not (student_dir / old_txt_name).exists()
    program = (
        student_dir / "code" / "Submission" / "Leaderboard.App" / "Program.cs"
    ).read_text(encoding="utf-8")
    assert "ProgramNew" in program

    payload = json.loads((output_dir / "rename_summary.json").read_text(encoding="utf-8"))
    assert payload["unique_students"] == 1
    assert payload["superseded_attempts"] == 1
    assert payload["results"][0]["discarded_attempts"] == 1


def test_diff_submissions_generates_snippet_reports(tmp_path: Path) -> None:
    dataset = _build_fake_blackboard_dataset(tmp_path)

    rename_submissions(
        submission_zip=str(dataset["bulk_zip"]),
        reports_dir=str(dataset["reports_zip"]),
        output_dir=str(dataset["output_dir"]),
        return_summary=True,
    )
    normalise_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
    )

    summary = diff_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
    )

    assert summary.total_students == 2
    assert summary.processed_students == 2
    assert summary.errored_students == 0

    student_report = (
        dataset["output_dir"] / "John_Smith_(11111111)" / "submission_report.md"
    )
    assert student_report.is_file()
    content = student_report.read_text(encoding="utf-8")
    assert "Submission Pipeline Report" in content
    assert "## Code Changes" in content
    assert "Leaderboard.App/Program.cs" in content

    summary_file = dataset["output_dir"] / "code_diff_summary.json"
    assert summary_file.is_file()
    assert (dataset["output_dir"] / "John_Smith_(11111111)" / "code_diff.json").is_file()


def test_diff_submissions_include_globs_filters_files(tmp_path: Path) -> None:
    dataset = _build_fake_blackboard_dataset(tmp_path)

    rename_submissions(
        submission_zip=str(dataset["bulk_zip"]),
        reports_dir=str(dataset["reports_zip"]),
        output_dir=str(dataset["output_dir"]),
        return_summary=True,
    )
    normalise_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
    )

    summary = diff_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
        include_globs=["*.cs"],
    )

    assert summary.total_students == 2
    assert summary.processed_students == 2

    student_report = (
        dataset["output_dir"] / "John_Smith_(11111111)" / "submission_report.md"
    )
    content = student_report.read_text(encoding="utf-8")
    assert "Leaderboard.App/Program.cs" in content
    assert "Directory.Build.props" not in content


def test_diff_submissions_ignores_line_ending_only_changes(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    student_code = submissions_dir / "Alice_Smith_(11111111)" / "code"
    student_code.mkdir(parents=True)

    starter_zip = tmp_path / "starter.zip"
    _write_zip(
        starter_zip,
        {
            "starter/Leaderboard.App/Program.cs": "class Program {\n    static void Main() {}\n}\n",
        },
    )

    (student_code / "Leaderboard.App").mkdir()
    (student_code / "Leaderboard.App" / "Program.cs").write_bytes(
        b"class Program {\r\n    static void Main() {}\r\n}\r\n"
    )

    summary = diff_submissions(
        submissions_dir=str(submissions_dir),
        starter_zip=str(starter_zip),
    )

    assert summary.total_students == 1
    assert summary.processed_students == 1
    assert summary.results[0].changed_files == 0

    diff_json = json.loads(
        (submissions_dir / "Alice_Smith_(11111111)" / "code_diff.json").read_text(
            encoding="utf-8"
        )
    )
    assert diff_json["changed_files"] == 0

    content = (
        submissions_dir / "Alice_Smith_(11111111)" / "submission_report.md"
    ).read_text(encoding="utf-8")
    assert "No code differences detected against starter." in content


def test_student_report_includes_validation_and_trx_sections(tmp_path: Path) -> None:
    dataset = _build_fake_blackboard_dataset(tmp_path)

    rename_submissions(
        submission_zip=str(dataset["bulk_zip"]),
        reports_dir=str(dataset["reports_zip"]),
        output_dir=str(dataset["output_dir"]),
        return_summary=True,
    )
    normalise_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
    )
    diff_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
    )

    student = dataset["output_dir"] / "John_Smith_(11111111)"
    _write_validate_results(
        student,
        [
            {
                "name": "build",
                "type": "command",
                "status": "pass",
                "exit_code": 0,
                "duration_s": 0.25,
            },
            {
                "name": "test",
                "type": "command",
                "status": "fail",
                "exit_code": 1,
                "duration_s": 0.5,
                "stderr": "tests failed",
            },
        ],
    )
    _write_trx_results(student, failed=True)

    write_student_pipeline_report(student)

    content = (student / "submission_report.md").read_text(encoding="utf-8")
    assert "## Overview" in content
    assert "- ✗ Validate: fail" in content
    assert "  - steps passed: 1/2" in content
    assert "## Checks" in content
    assert "- ✓ build: pass (command, exit 0, 0.250s)" in content
    assert "- ✗ test: fail (command, exit 1, 0.500s) - tests failed" in content
    assert "## Tests" in content
    assert "Failed tests:" in content
    assert "Expected 1 but got 2" in content


def test_diff_submissions_can_generate_pdf_reports(tmp_path: Path) -> None:
    dataset = _build_fake_blackboard_dataset(tmp_path)

    rename_submissions(
        submission_zip=str(dataset["bulk_zip"]),
        reports_dir=str(dataset["reports_zip"]),
        output_dir=str(dataset["output_dir"]),
        return_summary=True,
    )
    normalise_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
    )

    diff_submissions(
        submissions_dir=str(dataset["output_dir"]),
        starter_zip=str(dataset["starter_zip"]),
        pdf=True,
        limit=1,
    )

    assert (
        dataset["output_dir"] / "Jane_Doe_(22222222)" / "submission_report.pdf"
    ).is_file()


def test_normalise_requires_solution_file_and_structure_match(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "code_renamed"
    code_dir = submissions_dir / "John_Smith_(11111111)" / "code"
    wrapper = code_dir / "SubmissionWrapper"
    wrapper.mkdir(parents=True)

    # Deliberately omit .sln/.slnx.
    (wrapper / "Directory.Build.props").write_text("<Project />", encoding="utf-8")
    (wrapper / "Leaderboard.App").mkdir()
    (wrapper / "Leaderboard.App" / "Program.cs").write_text(
        "class Program {}", encoding="utf-8"
    )

    starter_zip = tmp_path / "starter.zip"
    _write_zip(
        starter_zip,
        {
            "CMP1140-LeaderboardStarter-master/Directory.Build.props": "<Project />",
            "CMP1140-LeaderboardStarter-master/Leaderboard.slnx": "solution",
            "CMP1140-LeaderboardStarter-master/Leaderboard.App/Program.cs": "class Program {}",
        },
    )

    summary = normalise_submissions(
        submissions_dir=str(submissions_dir),
        starter_zip=str(starter_zip),
    )

    assert summary.total_students == 1
    assert summary.flattened_students == 0
    assert summary.results[0].status == "structure-mismatch"
    assert (wrapper / "Directory.Build.props").is_file()


def test_normalise_selects_valid_interior_root(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    code_dir = submissions_dir / "Jane" / "code"
    outer = code_dir / "O"
    inner = outer / "short-starter"
    inner.mkdir(parents=True)

    (inner / "props").write_text("<Project />", encoding="utf-8")
    (inner / "main.slnx").write_text("solution", encoding="utf-8")
    (inner / "App").mkdir()
    (inner / "App" / "main.cs").write_text("class Program {}", encoding="utf-8")

    starter_zip = tmp_path / "starter.zip"
    _write_zip(
        starter_zip,
        {
            "short-starter/props": "<Project />",
            "short-starter/main.slnx": "solution",
            "short-starter/App/main.cs": "class Program {}",
        },
    )

    summary = normalise_submissions(
        submissions_dir=str(submissions_dir),
        starter_zip=str(starter_zip),
    )

    assert summary.total_students == 1
    assert summary.flattened_students == 1
    assert summary.results[0].status == "flattened"
    assert (code_dir / "main.slnx").is_file()
    assert not outer.exists()


# ---------------------------------------------------------------------------
# Report tests
# ---------------------------------------------------------------------------


def _write_validate_results(student_dir: Path, steps: list[dict]) -> None:
    """Write a minimal validate_results.json for a student."""
    overall = "pass" if all(s["status"] == "pass" for s in steps) else "fail"
    (student_dir / "validate_results.json").write_text(
        json.dumps(
            {
                "student": student_dir.name,
                "validated_at": "2026-03-27T00:00:00+00:00",
                "status": overall,
                "steps": steps,
            }
        ),
        encoding="utf-8",
    )


def _write_trx_results(student_dir: Path, failed: bool = False) -> None:
    trx_dir = student_dir / "code" / "Leaderboard.Tests" / "TestResults"
    trx_dir.mkdir(parents=True, exist_ok=True)
    outcome = "Failed" if failed else "Passed"
    failed_count = "1" if failed else "0"
    passed_count = "0" if failed else "1"
    error_info = (
        "<Output><ErrorInfo><Message>Expected 1 but got 2</Message></ErrorInfo></Output>"
        if failed
        else ""
    )
    (trx_dir / "TestResults.trx").write_text(
        (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">\n'
            "  <Results>\n"
            f'    <UnitTestResult testName="Leaderboard.Tests.SampleTests.TestA" duration="00:00:00.1230000" outcome="{outcome}">{error_info}</UnitTestResult>\n'
            "  </Results>\n"
            '  <ResultSummary outcome="Completed">\n'
            f'    <Counters total="1" executed="1" passed="{passed_count}" failed="{failed_count}" error="0" timeout="0" />\n'
            "    <Output><StdOut>sample stdout</StdOut></Output>\n"
            "  </ResultSummary>\n"
            "</TestRun>\n"
        ),
        encoding="utf-8",
    )


def _write_band_descriptors(path: Path, criteria=None) -> None:
    """Write a minimal band descriptors CSV for testing."""
    if criteria is None:
        criteria = [
            ("LO2.1", 0.25, "Algorithm selection for ranking"),
        ]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Weight", "Criterion", "Band", "Default mark", "Descriptor"])
        for crit_id, weight, _label in criteria:
            for band, mark, desc in [
                ("Fail", 35, f"Poor performance in {crit_id}."),
                ("Pass", 45, f"Adequate performance in {crit_id}."),
                ("2:2", 55, f"Competent performance in {crit_id}."),
                ("2:1", 65, f"Good performance in {crit_id}."),
                ("1", 75, f"Excellent performance in {crit_id}."),
                ("Exceptional", 85, f"Outstanding performance in {crit_id}."),
            ]:
                writer.writerow([weight, crit_id, band, mark, desc])


def test_build_report_produces_csv_with_validate_columns(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    submissions_dir.mkdir()

    student_a = submissions_dir / "Alice_Smith_(11111111)"
    student_b = submissions_dir / "Bob_Jones_(22222222)"
    student_a.mkdir()
    student_b.mkdir()

    _write_validate_results(
        student_a,
        [
            {"name": "build", "status": "pass"},
            {"name": "test", "status": "fail"},
        ],
    )
    _write_validate_results(
        student_b,
        [
            {"name": "build", "status": "pass"},
            {"name": "test", "status": "pass"},
        ],
    )

    # Write a minimal normalise_summary.json so normalise_status is populated.
    (submissions_dir / "normalise_summary.json").write_text(
        json.dumps(
            {
                "results": [
                    {"student": "Alice_Smith_(11111111)", "status": "flattened"},
                    {"student": "Bob_Jones_(22222222)", "status": "unchanged"},
                ]
            }
        ),
        encoding="utf-8",
    )

    summary = build_report(submissions_dir=submissions_dir)

    assert summary.total_students == 2
    assert summary.step_names == ["build", "test"]

    csv_path = Path(summary.output_file)
    assert csv_path.exists()
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert len(rows) == 2

    alice = next(r for r in rows if "Alice" in r["student"])
    bob = next(r for r in rows if "Bob" in r["student"])

    assert alice["normalise_status"] == "flattened"
    assert alice["validate_status"] == "fail"
    assert alice["step:build"] == "pass"
    assert alice["step:test"] == "fail"
    assert alice["steps_passed"] == "1"
    assert alice["steps_failed"] == "1"

    assert bob["validate_status"] == "pass"
    assert bob["step:test"] == "pass"
    assert bob["steps_passed"] == "2"


def test_build_report_includes_diff_columns_when_diff_summary_present(
    tmp_path: Path,
) -> None:
    submissions_dir = tmp_path / "subs"
    submissions_dir.mkdir()

    student_a = submissions_dir / "Alice_Smith_(11111111)"
    student_b = submissions_dir / "Bob_Jones_(22222222)"
    student_a.mkdir()
    student_b.mkdir()

    (submissions_dir / "code_diff_summary.json").write_text(
        json.dumps(
            {
                "results": [
                    {
                        "student": "Alice_Smith_(11111111)",
                        "status": "success",
                        "added_files": 1,
                        "modified_files": 3,
                        "removed_files": 0,
                        "changed_files": 4,
                    },
                    {
                        "student": "Bob_Jones_(22222222)",
                        "status": "success",
                        "added_files": 0,
                        "modified_files": 1,
                        "removed_files": 0,
                        "changed_files": 1,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    summary = build_report(submissions_dir=submissions_dir)

    csv_path = Path(summary.output_file)
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert len(rows) == 2

    alice = next(r for r in rows if "Alice" in r["student"])
    assert alice["diff_changed"] == "4"
    assert alice["diff_modified"] == "3"
    assert "diff_added" in alice

    bob = next(r for r in rows if "Bob" in r["student"])
    assert bob["diff_changed"] == "1"


def test_report_cli_command(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    submissions_dir.mkdir()

    student = submissions_dir / "Alice_Smith_(11111111)"
    student.mkdir()
    _write_validate_results(student, [{"name": "build", "status": "pass"}])

    runner = CliRunner()
    result = runner.invoke(cli, ["report", "-i", str(submissions_dir)])

    assert result.exit_code == 0, result.output
    assert "cohort_report.csv" in result.output
    assert (submissions_dir / "cohort_report.csv").exists()


def test_prepare_marking_inputs_builds_structured_evidence(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    student = submissions_dir / "Alice_Smith_(11111111)"
    student.mkdir(parents=True)

    _write_validate_results(
        student,
        [
            {"name": "build", "status": "pass"},
            {"name": "test", "status": "fail"},
        ],
    )
    (student / "code_diff.json").write_text(
        json.dumps(
            {
                "changed_files": 2,
                "added_files": 0,
                "modified_files": 2,
                "removed_files": 0,
                "diffs": [{"path": "Leaderboard.Core/LeaderboardService.cs"}],
            }
        ),
        encoding="utf-8",
    )
    (student / "submission_report.md").write_text(
        "# Submission Pipeline Report\n\n## Overview\n",
        encoding="utf-8",
    )

    briefing = tmp_path / "briefing.txt"
    briefing.write_text(
        (
            "Module code & title\n"
            "CMP1140 Algorithms and Data Structures\n"
            "Assessment title\n"
            "Assignment (Assessment Item 1)\n"
            "LO2: Demonstrate the ability to select and apply algorithms to a problem\n"
            "Required improvements:\n"
            "1. Replace naive lookup.\n"
            "2. Improve ranking strategy.\n"
            "Constraints:\n"
            "- Up to 50,000 players.\n"
            "- Frequent updates.\n"
            "Stretch tasks:\n"
            "- Players near me.\n"
        ),
        encoding="utf-8",
    )
    descriptors = tmp_path / "band_descriptors.csv"
    _write_band_descriptors(
        descriptors,
        criteria=[
            ("LO2.1", 0.25, "Algorithm selection for ranking"),
            ("LO2.2", 0.10, "Justification and evaluation"),
            ("LO3.1", 0.25, "Data structure selection for lookup & storage"),
            ("LO3.2", 0.20, "Correctness under constraints"),
            ("LO4.1", 0.15, "Sustainability-aware decision making"),
            ("LO4.2", 0.05, "Evidence or reasoned argument"),
        ],
    )

    summary = prepare_marking_inputs(
        submissions_dir=str(submissions_dir),
        briefing_file=str(briefing),
        band_descriptors_file=str(descriptors),
    )

    assert summary.total_students == 1
    materials = json.loads(Path(summary.materials_file).read_text(encoding="utf-8"))
    assert materials["assessment_title"] == "Assignment (Assessment Item 1)"
    assert len(materials["rubric_criteria"]) == 6

    llm_input = json.loads(
        (student / "marking" / "llm_marking_input.json").read_text(encoding="utf-8")
    )
    assert llm_input["submission_evidence"]["student"] == "Alice_Smith_(11111111)"
    assert llm_input["submission_evidence"]["code_diff_summary"]["changed_files"] == 2
    assert llm_input["submission_evidence"]["validate_results"]["status"] == "fail"
    assert (
        llm_input["submission_evidence"]["code_diff_evidence"][0]["path"]
        == "Leaderboard.Core/LeaderboardService.cs"
    )

    prompt = (student / "marking" / "llm_marking_prompt.json").read_text(
        encoding="utf-8"
    )
    assert "required_output_schema" in prompt


def test_mark_cli_command(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    student = submissions_dir / "Alice_Smith_(11111111)"
    student.mkdir(parents=True)
    (student / "submission_report.md").write_text("# Report\n", encoding="utf-8")

    briefing = tmp_path / "briefing.txt"
    descriptors = tmp_path / "band_descriptors.csv"
    briefing.write_text("Assessment title\nAssignment\n", encoding="utf-8")
    _write_band_descriptors(descriptors)

    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "mark",
            "-i",
            str(submissions_dir),
            "--briefing",
            str(briefing),
            "--band-descriptors",
            str(descriptors),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Marking inputs prepared" in result.output
    assert (student / "marking" / "llm_marking_input.json").exists()


def test_score_marking_inputs_locally_writes_structured_output(
    tmp_path: Path, monkeypatch
) -> None:
    submissions_dir = tmp_path / "subs"
    student = submissions_dir / "Alice_Smith_(11111111)"
    student.mkdir(parents=True)
    (student / "submission_report.md").write_text("# Report\n", encoding="utf-8")

    briefing = tmp_path / "briefing.txt"
    descriptors = tmp_path / "band_descriptors.csv"
    briefing.write_text("Assessment title\nAssignment\n", encoding="utf-8")
    _write_band_descriptors(descriptors)

    prepare_marking_inputs(
        submissions_dir=str(submissions_dir),
        briefing_file=str(briefing),
        band_descriptors_file=str(descriptors),
    )

    seen: dict[str, object] = {}

    def fake_call_ollama_chat(**kwargs):
        seen["model"] = kwargs["model"]
        seen["schema"] = kwargs["schema"]
        return (
            json.dumps(
                {
                    "student": "Alice_Smith_(11111111)",
                    "criteria": [
                        {
                            "id": "lo2_1",
                            "label": "LO2.1",
                            "max_marks": 100,
                            "weight_percent": 25,
                            "awarded_marks": 45,
                            "band": "Pass",
                            "judgement": "Test summary",
                            "evidence": [
                                {
                                    "source": "submission_report.md",
                                    "quote_or_fact": "Report exists",
                                }
                            ],
                            "feedback_points": ["Test feedback"],
                            "confidence": 0.8,
                            "needs_human_review": False,
                        }
                    ],
                    "totals": {"awarded_marks": 45, "max_marks": 100},
                    "overall_feedback": {
                        "summary": "Test summary",
                        "strengths": [],
                        "improvements": [],
                    },
                    "needs_human_review": False,
                }
            ),
            json.dumps({"message": {"content": "ok"}}),
            "",
        )

    monkeypatch.setattr("autograde.runners.mark._call_ollama_chat", fake_call_ollama_chat)

    summary = score_marking_inputs_locally(
        submissions_dir=str(submissions_dir),
        model="llama3.1:8b",
    )

    assert summary.scored_students == 1
    assert seen["model"] == "llama3.1:8b"
    assert seen["schema"]["type"] == "object"
    payload = json.loads(
        (student / "marking" / "llm_marking.json").read_text(encoding="utf-8")
    )
    assert payload["student"] == "Alice_Smith_(11111111)"
    assert payload["totals"]["awarded_marks"] == 45
    assert (student / "marking" / "llm_marking_raw_output.txt").exists()
    assert (student / "marking" / "llm_marking_raw_error.txt").exists()


def test_score_local_cli_command(tmp_path: Path, monkeypatch) -> None:
    submissions_dir = tmp_path / "subs"
    student = submissions_dir / "Alice_Smith_(11111111)"
    student.mkdir(parents=True)
    (student / "submission_report.md").write_text("# Report\n", encoding="utf-8")

    briefing = tmp_path / "briefing.txt"
    descriptors = tmp_path / "band_descriptors.csv"
    briefing.write_text("Assessment title\nAssignment\n", encoding="utf-8")
    _write_band_descriptors(descriptors)

    prepare_marking_inputs(
        submissions_dir=str(submissions_dir),
        briefing_file=str(briefing),
        band_descriptors_file=str(descriptors),
    )

    def fake_call_ollama_chat(**kwargs):
        return (
            json.dumps(
                {
                    "student": "Alice_Smith_(11111111)",
                    "criteria": [
                        {
                            "id": "lo2_1",
                            "label": "LO2.1",
                            "max_marks": 100,
                            "weight_percent": 25,
                            "awarded_marks": 45,
                            "band": "Pass",
                            "judgement": "Test summary",
                            "evidence": [
                                {
                                    "source": "submission_report.md",
                                    "quote_or_fact": "Report exists",
                                }
                            ],
                            "feedback_points": ["Test feedback"],
                            "confidence": 0.8,
                            "needs_human_review": False,
                        }
                    ],
                    "totals": {"awarded_marks": 45, "max_marks": 100},
                    "overall_feedback": {
                        "summary": "Test summary",
                        "strengths": [],
                        "improvements": [],
                    },
                    "needs_human_review": False,
                }
            ),
            json.dumps({"message": {"content": "ok"}}),
            "",
        )

    monkeypatch.setattr("autograde.runners.mark._call_ollama_chat", fake_call_ollama_chat)

    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "score-local",
            "-i",
            str(submissions_dir),
            "--model",
            "llama3.1:8b",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Local scoring complete" in result.output
    assert (student / "marking" / "llm_marking.json").exists()


def test_score_local_cli_config_keeps_model_name(tmp_path: Path, monkeypatch) -> None:
    submissions_dir = tmp_path / "subs"
    student = submissions_dir / "Alice_Smith_(11111111)"
    student.mkdir(parents=True)
    (student / "submission_report.md").write_text("# Report\n", encoding="utf-8")

    briefing = tmp_path / "briefing.txt"
    descriptors = tmp_path / "band_descriptors.csv"
    briefing.write_text("Assessment title\nAssignment\n", encoding="utf-8")
    _write_band_descriptors(descriptors)

    prepare_marking_inputs(
        submissions_dir=str(submissions_dir),
        briefing_file=str(briefing),
        band_descriptors_file=str(descriptors),
    )

    config = tmp_path / "config.toml"
    config.write_text(
        f"""
[run]
output = "{submissions_dir.name}"

[mark]
model = "llama3.1:8b"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    seen: dict[str, object] = {}

    def fake_call_ollama_chat(**kwargs):
        seen["model"] = kwargs["model"]
        return (
            json.dumps(
                {
                    "student": "Alice_Smith_(11111111)",
                    "criteria": [
                        {
                            "id": "lo2_1",
                            "label": "LO2.1",
                            "max_marks": 100,
                            "weight_percent": 25,
                            "awarded_marks": 45,
                            "band": "Pass",
                            "judgement": "Test summary",
                            "evidence": [
                                {
                                    "source": "submission_report.md",
                                    "quote_or_fact": "Report exists",
                                }
                            ],
                            "feedback_points": ["Test feedback"],
                            "confidence": 0.8,
                            "needs_human_review": False,
                        }
                    ],
                    "totals": {"awarded_marks": 45, "max_marks": 100},
                    "overall_feedback": {
                        "summary": "Test summary",
                        "strengths": [],
                        "improvements": [],
                    },
                    "needs_human_review": False,
                }
            ),
            json.dumps({"message": {"content": "ok"}}),
            "",
        )

    monkeypatch.setattr("autograde.runners.mark._call_ollama_chat", fake_call_ollama_chat)

    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "score-local",
            "-C",
            str(config),
        ],
    )

    assert result.exit_code == 0, result.output
    assert seen["model"] == "llama3.1:8b"
    assert (student / "marking" / "llm_marking.json").exists()


def test_generate_feedback_from_marking_renders_consistent_feedback(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    student = submissions_dir / "Alice_Smith_(11111111)"
    marking_dir = student / "marking"
    marking_dir.mkdir(parents=True)

    (marking_dir / "llm_marking.json").write_text(
        json.dumps(
            {
                "student": "Alice_Smith_(11111111)",
                "criteria": [
                    {
                        "id": "algorithm_selection",
                        "label": "Algorithm selection for ranking",
                        "max_marks": 25,
                        "awarded_marks": 20,
                        "band": "1",
                        "judgement": "Good overall algorithm choice.",
                        "feedback_points": [
                            "Your ranking strategy is clearly improved over the starter version.",
                            "You should justify update costs more explicitly.",
                        ],
                        "confidence": 0.88,
                        "needs_human_review": False,
                    }
                ],
                "totals": {"awarded_marks": 72, "max_marks": 100},
                "overall_feedback": {
                    "summary": "A strong submission with clear technical improvement.",
                    "strengths": ["Good structural improvement."],
                    "improvements": ["Explain trade-offs more clearly."],
                },
                "needs_human_review": False,
            }
        ),
        encoding="utf-8",
    )

    summary = generate_feedback_from_marking(str(submissions_dir))

    assert summary.generated_students == 1
    feedback = (marking_dir / "feedback.md").read_text(encoding="utf-8")
    assert "# Feedback Report: Alice_Smith_(11111111)" in feedback
    assert "- Mark: 72/100" in feedback
    assert "## Strengths" in feedback
    assert "## Criteria" in feedback
    assert "Algorithm selection for ranking" in feedback


def test_feedback_cli_command(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    student = submissions_dir / "Alice_Smith_(11111111)"
    marking_dir = student / "marking"
    marking_dir.mkdir(parents=True)
    (marking_dir / "llm_marking.json").write_text(
        json.dumps(
            {
                "student": "Alice_Smith_(11111111)",
                "criteria": [],
                "totals": {"awarded_marks": 72, "max_marks": 100},
                "overall_feedback": {
                    "summary": "Summary",
                    "strengths": [],
                    "improvements": [],
                },
                "needs_human_review": False,
            }
        ),
        encoding="utf-8",
    )

    runner = CliRunner()
    result = runner.invoke(cli, ["feedback", "-i", str(submissions_dir)])

    assert result.exit_code == 0, result.output
    assert "Feedback generation complete" in result.output
    assert (marking_dir / "feedback.md").exists()
