"""Integration tests for rename/normalise/run pipeline using fake bulk submissions."""

import csv
import json
import sys
from pathlib import Path
from zipfile import ZipFile

from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import autograde.runners.diff as diff_runner
from autograde.cli import cli
from autograde.runners.cleanup import cleanup_submissions
from autograde.runners.diff import diff_submissions
from autograde.runners.github_classroom import build_github_classroom_gradebook
from autograde.runners.normalise import normalise_submissions
from autograde.runners.rename import rename_submissions
from autograde.runners.report import build_report
from autograde.runners.student_report import write_student_pipeline_report


def _write_zip(zip_path: Path, files: dict[str, str]) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(zip_path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)


def _write_csv(csv_path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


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


def test_rename_keeps_latest_attempt_and_flags_discarded_attempts(
    tmp_path: Path,
) -> None:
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
    _write_zip(
        old_zip, {"Submission/Leaderboard.App/Program.cs": "class ProgramOld {}\n"}
    )
    _write_zip(
        new_zip, {"Submission/Leaderboard.App/Program.cs": "class ProgramNew {}\n"}
    )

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

    payload = json.loads(
        (output_dir / "rename_summary.json").read_text(encoding="utf-8")
    )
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
    assert (
        dataset["output_dir"] / "John_Smith_(11111111)" / "code_diff.json"
    ).is_file()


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


def test_diff_submissions_can_generate_pdf_reports(tmp_path: Path, monkeypatch) -> None:
    dataset = _build_fake_blackboard_dataset(tmp_path)

    def fake_md_to_pdf(md_path: Path, pdf_path: Path) -> None:
        assert md_path.is_file()
        pdf_path.write_text("pdf", encoding="utf-8")

    monkeypatch.setattr(diff_runner, "_md_to_pdf", fake_md_to_pdf)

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


def test_cleanup_submissions_removes_configured_build_dirs(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    code_dir = submissions_dir / "Alice_Smith_(11111111)" / "code"
    (code_dir / "Leaderboard.App" / "bin" / "Debug").mkdir(parents=True)
    (code_dir / "Leaderboard.App" / "obj" / "Debug").mkdir(parents=True)
    (code_dir / "Leaderboard.App" / "bin" / "Debug" / "app.dll").write_text(
        "binary", encoding="utf-8"
    )
    (code_dir / "Leaderboard.App" / "obj" / "Debug" / "app.o").write_text(
        "object", encoding="utf-8"
    )
    (code_dir / "Leaderboard.App" / "Program.cs").write_text(
        "class Program {}", encoding="utf-8"
    )

    summary = cleanup_submissions(
        submissions_dir=str(submissions_dir),
        remove_dirs=["bin", "obj"],
    )

    assert summary.total_students == 1
    assert summary.processed_students == 1
    assert summary.removed_paths == 2
    assert not (code_dir / "Leaderboard.App" / "bin").exists()
    assert not (code_dir / "Leaderboard.App" / "obj").exists()
    assert (code_dir / "Leaderboard.App" / "Program.cs").exists()


def test_cleanup_cli_command(tmp_path: Path) -> None:
    submissions_dir = tmp_path / "subs"
    code_dir = submissions_dir / "Alice_Smith_(11111111)" / "code"
    (code_dir / "Leaderboard.App" / "bin" / "Debug").mkdir(parents=True)
    (code_dir / "Leaderboard.App" / "bin" / "Debug" / "app.dll").write_text(
        "binary", encoding="utf-8"
    )

    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["cleanup", "-i", str(submissions_dir), "--remove-dir", "bin"],
    )

    assert result.exit_code == 0, result.output
    assert "Cleanup complete" in result.output
    assert not (code_dir / "Leaderboard.App" / "bin").exists()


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


def _write_github_classroom_export(
    csv_path: Path,
    assignment_name: str,
    grades: list[tuple],
) -> None:
    rows = []
    for grade in grades:
        student_id = grade[0]
        points_awarded = grade[1]
        submission_timestamp = grade[2] if len(grade) > 2 else "2026-05-01 12:00:00 UTC"
        rows.append(
            {
                "assignment_name": assignment_name,
                "assignment_url": "https://classroom.github.com/example",
                "starter_code_url": "https://api.github.com/repos/example/starter",
                "github_username": student_id or "missing-roster-user",
                "roster_identifier": (
                    f"{student_id}@students.lincoln.ac.uk" if student_id else ""
                ),
                "student_repository_name": f"repo-{student_id or 'missing'}",
                "student_repository_url": "https://github.com/example/repo",
                "submission_timestamp": submission_timestamp,
                "points_awarded": str(points_awarded),
                "points_available": "1",
            }
        )
    _write_csv(
        csv_path,
        [
            "assignment_name",
            "assignment_url",
            "starter_code_url",
            "github_username",
            "roster_identifier",
            "student_repository_name",
            "student_repository_url",
            "submission_timestamp",
            "points_awarded",
            "points_available",
        ],
        rows,
    )


def test_github_classroom_gradebook_scales_passes_into_blackboard_template(
    tmp_path: Path,
) -> None:
    input_dir = tmp_path / "gh_classroom"
    grade_column = "Assessment Item 2 [Total Pts: 100 Score] |123"
    template = input_dir / "gc_template.csv"
    _write_csv(
        template,
        [
            "Last Name",
            "First Name",
            "Username",
            "Student ID",
            "Last Access",
            "Availability",
            grade_column,
        ],
        [
            {
                "Last Name": "Smith",
                "First Name": "Alice",
                "Username": "11111111",
                "Student ID": "11111111",
                "Last Access": "",
                "Availability": "Yes",
                grade_column: "",
            },
            {
                "Last Name": "Jones",
                "First Name": "Bob",
                "Username": "22222222",
                "Student ID": "22222222",
                "Last Access": "",
                "Availability": "Yes",
                grade_column: "",
            },
            {
                "Last Name": "Taylor",
                "First Name": "Cara",
                "Username": "33333333",
                "Student ID": "33333333",
                "Last Access": "",
                "Availability": "Yes",
                grade_column: "",
            },
            {
                "Last Name": "Wilson",
                "First Name": "Dana",
                "Username": "44444444",
                "Student ID": "44444444",
                "Last Access": "",
                "Availability": "Yes",
                grade_column: "",
            },
        ],
    )

    _write_github_classroom_export(
        input_dir / "workshop-1-grades-1.csv",
        "Workshop 1",
        [("11111111", 1), ("22222222", 1), ("99999999", 1), ("", 0)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-2-grades-1.csv",
        "Workshop 2",
        [("11111111", 1), ("22222222", 0)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-3-grades-1.csv",
        "Workshop 3",
        [("11111111", 1), ("33333333", 1)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-4-grades-1.csv",
        "Workshop 4",
        [("11111111", 0), ("22222222", 0)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-5-grades-1.csv",
        "Workshop 5",
        [("11111111", 0), ("22222222", 1), ("33333333", 1)],
    )

    summary = build_github_classroom_gradebook(
        input_dir=str(input_dir),
        template_file=str(template),
    )

    assert summary.total_assignments == 5
    assert summary.total_students == 4
    assert summary.matched_students == 3
    assert summary.rows_without_roster_identifier == 1
    assert summary.unmatched_grade_student_ids == ["99999999"]
    assert [(bucket.label, bucket.count) for bucket in summary.histogram] == [
        ("No submissions", 1),
        ("40", 2),
        ("60", 1),
    ]
    assert len(summary.unmatched_handles) == 1
    assert summary.unmatched_handles[0].github_username == "missing-roster-user"

    rows = list(
        csv.DictReader(Path(summary.output_file).open(encoding="utf-8-sig", newline=""))
    )
    alice = next(row for row in rows if row["Student ID"] == "11111111")
    bob = next(row for row in rows if row["Student ID"] == "22222222")
    cara = next(row for row in rows if row["Student ID"] == "33333333")
    dana = next(row for row in rows if row["Student ID"] == "44444444")

    assert alice[grade_column] == "60"
    assert bob[grade_column] == "40"
    assert cara[grade_column] == "40"
    assert dana[grade_column] == ""
    assert alice["Last Name"] == "Smith"
    assert Path(summary.summary_file).is_file()
    assert Path(summary.histogram_file).is_file()
    assert Path(summary.histogram_svg_file).is_file()
    assert Path(summary.unmatched_handles_file).is_file()

    histogram_rows = list(
        csv.DictReader(Path(summary.histogram_file).open(encoding="utf-8"))
    )
    assert histogram_rows == [
        {"score": "", "label": "No submissions", "count": "1"},
        {"score": "40", "label": "40", "count": "2"},
        {"score": "60", "label": "60", "count": "1"},
    ]

    unmatched_rows = list(
        csv.DictReader(Path(summary.unmatched_handles_file).open(encoding="utf-8"))
    )
    assert unmatched_rows[0]["github_username"] == "missing-roster-user"
    assert unmatched_rows[0]["assignment_name"] == "Workshop 1"


def test_github_classroom_admin_report_applies_daily_late_penalties(
    tmp_path: Path,
) -> None:
    input_dir = tmp_path / "gh_classroom"
    grade_column = "Assessment Item 2 [Total Pts: 100 Score] |123"
    template = input_dir / "gc_template.csv"
    _write_csv(
        template,
        ["Last Name", "First Name", "Username", "Student ID", grade_column],
        [
            {
                "Last Name": "Smith",
                "First Name": "Alice",
                "Username": "11111111",
                "Student ID": "11111111",
                grade_column: "",
            }
        ],
    )

    deadline = "2026-05-12T17:00:00+01:00"
    on_time = "2026-05-12 15:59:00 UTC"
    one_minute_late = "2026-05-12 16:01:00 UTC"

    _write_github_classroom_export(
        input_dir / "workshop-1-grades-1.csv",
        "Workshop 1",
        [("11111111", 1, on_time)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-2-grades-1.csv",
        "Workshop 2",
        [("11111111", 1, on_time)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-3-grades-1.csv",
        "Workshop 3",
        [("11111111", 1, on_time)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-4-grades-1.csv",
        "Workshop 4",
        [("11111111", 1, one_minute_late)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-5-grades-1.csv",
        "Workshop 5",
        [("99999999", 0, on_time)],
    )

    summary = build_github_classroom_gradebook(
        input_dir=str(input_dir),
        template_file=str(template),
        deadline=deadline,
        submission_timestamp_source="csv",
    )

    assert summary.deadline == "2026-05-12T17:00:00+01:00"
    assert summary.admin_report_file is not None
    assert summary.late_submission_count == 1
    assert summary.submission_timestamp_source == "csv"

    upload_rows = list(
        csv.DictReader(Path(summary.output_file).open(encoding="utf-8-sig"))
    )
    assert upload_rows[0][grade_column] == "80"

    rows = list(csv.DictReader(Path(summary.admin_report_file).open(encoding="utf-8")))
    assert len(rows) == 1
    row = rows[0]

    assert row["portfolio_merit_mark"] == "80"
    assert row["portfolio_late_mark"] == "78"

    assert row["Workshop 4 days_late"] == "1"
    assert row["Workshop 4 merit_mark"] == "100"
    assert row["Workshop 4 late_mark"] == "90"
    assert row["Workshop 4 submission_timestamp"] == one_minute_late
    assert row["Workshop 4 classroom_submission_timestamp"] == one_minute_late
    assert row["Workshop 4 submission_timestamp_source"] == "csv"

    assert row["Workshop 5 submission_timestamp"] == ""
    assert row["Workshop 5 days_late"] == ""
    assert row["Workshop 5 merit_mark"] == "0"
    assert row["Workshop 5 late_mark"] == "0"


def test_github_classroom_admin_report_can_use_latest_commit_timestamps(
    tmp_path: Path,
) -> None:
    input_dir = tmp_path / "gh_classroom"
    grade_column = "Assessment Item 2 [Total Pts: 100 Score] |123"
    template = input_dir / "gc_template.csv"
    _write_csv(
        template,
        ["Last Name", "First Name", "Username", "Student ID", grade_column],
        [
            {
                "Last Name": "Smith",
                "First Name": "Alice",
                "Username": "11111111",
                "Student ID": "11111111",
                grade_column: "",
            }
        ],
    )

    deadline = "2026-05-12T17:00:00+01:00"
    classroom_timestamp = "2026-04-28 10:07:57 UTC"
    latest_commit_timestamp = "2026-05-12T16:01:00Z"
    lookup_urls = []

    def fake_latest_commit_lookup(repository_url: str) -> str:
        lookup_urls.append(repository_url)
        return latest_commit_timestamp

    _write_github_classroom_export(
        input_dir / "workshop-1-grades-1.csv",
        "Workshop 1",
        [("11111111", 1, classroom_timestamp)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-2-grades-1.csv",
        "Workshop 2",
        [("11111111", 0, "")],
    )

    summary = build_github_classroom_gradebook(
        input_dir=str(input_dir),
        template_file=str(template),
        deadline=deadline,
        latest_commit_timestamp_lookup=fake_latest_commit_lookup,
    )

    assert summary.submission_timestamp_source == "latest-commit"
    assert summary.admin_report_file is not None
    assert summary.late_submission_count == 1
    assert lookup_urls == ["https://github.com/example/repo"]

    rows = list(csv.DictReader(Path(summary.admin_report_file).open(encoding="utf-8")))
    row = rows[0]

    assert row["portfolio_merit_mark"] == "50"
    assert row["portfolio_late_mark"] == "45"
    assert row["Workshop 1 submission_timestamp"] == latest_commit_timestamp
    assert row["Workshop 1 classroom_submission_timestamp"] == classroom_timestamp
    assert row["Workshop 1 submission_timestamp_source"] == "latest-commit"
    assert row["Workshop 1 days_late"] == "1"
    assert row["Workshop 1 late_mark"] == "90"
    assert row["Workshop 2 submission_timestamp"] == ""
    assert row["Workshop 2 submission_timestamp_source"] == ""
    assert row["Workshop 2 days_late"] == ""
    assert row["Workshop 2 merit_mark"] == "0"
    assert row["Workshop 2 late_mark"] == "0"


def test_github_classroom_cli_command(tmp_path: Path) -> None:
    input_dir = tmp_path / "gh_classroom"
    grade_column = "Coursework [Total Pts: 100 Score] |456"
    template = input_dir / "gc_template.csv"
    output = input_dir / "upload.csv"
    _write_csv(
        template,
        ["Last Name", "First Name", "Username", "Student ID", grade_column],
        [
            {
                "Last Name": "Smith",
                "First Name": "Alice",
                "Username": "11111111",
                "Student ID": "11111111",
                grade_column: "",
            }
        ],
    )
    _write_github_classroom_export(
        input_dir / "workshop-1-grades-1.csv",
        "Workshop 1",
        [("11111111", 1)],
    )
    _write_github_classroom_export(
        input_dir / "workshop-2-grades-1.csv",
        "Workshop 2",
        [("11111111", 0)],
    )

    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "github-classroom",
            "-i",
            str(input_dir),
            "-t",
            str(template),
            "-o",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "GitHub Classroom gradebook written" in result.output
    assert "Histogram:" in result.output
    assert "Unmatched handles:" in result.output
    rows = list(csv.DictReader(output.open(encoding="utf-8-sig", newline="")))
    assert rows[0][grade_column] == "50"
    assert (input_dir / "upload_summary.json").is_file()
    assert (input_dir / "upload_histogram.csv").is_file()
    assert (input_dir / "upload_histogram.svg").is_file()
    assert (input_dir / "upload_unmatched_handles.csv").is_file()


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
