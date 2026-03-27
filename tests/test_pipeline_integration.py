"""Integration tests for rename/normalise/run pipeline using fake bulk submissions."""

import json
import sys
from pathlib import Path
from zipfile import ZipFile

from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from autograde.cli import cli
from autograde.runners.diff import diff_submissions
from autograde.runners.normalise import normalise_submissions
from autograde.runners.rename import rename_submissions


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

    student_report = dataset["output_dir"] / "John_Smith_(11111111)" / "code_diff.md"
    assert student_report.is_file()
    content = student_report.read_text(encoding="utf-8")
    assert "Code Diff Report" in content
    assert "Leaderboard.App/Program.cs" in content

    summary_file = dataset["output_dir"] / "code_diff_summary.json"
    assert summary_file.is_file()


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

    student_report = dataset["output_dir"] / "John_Smith_(11111111)" / "code_diff.md"
    content = student_report.read_text(encoding="utf-8")
    assert "Leaderboard.App/Program.cs" in content
    assert "Directory.Build.props" not in content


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
    submissions_dir = tmp_path / "code_renamed"
    code_dir = submissions_dir / "Jane_Doe_(22222222)" / "code"
    outer = code_dir / "OuterWrapper"
    inner = outer / "cmp1140-2526-assessment-item-1-leaderboard-application-CMP1140-LeaderboardStarter-master"
    inner.mkdir(parents=True)

    (inner / "Directory.Build.props").write_text("<Project />", encoding="utf-8")
    (inner / "Leaderboard.slnx").write_text("solution", encoding="utf-8")
    (inner / "Leaderboard.App").mkdir()
    (inner / "Leaderboard.App" / "Program.cs").write_text(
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
    assert summary.flattened_students == 1
    assert summary.results[0].status == "flattened"
    assert (code_dir / "Leaderboard.slnx").is_file()
    assert not outer.exists()
