
# autograde

Modern CLI tools for processing and normalizing Blackboard bulk downloads locally, with a focus on reproducible, auditable workflows for student code submissions.

## Features
- Reconcile code and report bulk downloads by student name
- Prepare and normalize submissions for downstream testing
- End-to-end preprocessing pipeline with audit trail
- All processing is local—no student data leaves your machine

## Prerequisites
- Python 3.8 or newer
- (Recommended) A local virtual environment

## Installation
1. Clone this repository and navigate to its directory.
2. Create and activate a virtual environment:
	```bash
	python -m venv .venv
	source .venv/bin/activate  # On Windows: .venv\Scripts\activate
	```
3. Install autograde in editable mode:
	```bash
	pip install -e .
	```

## Development
Install development tools and enable pre-commit before working on changes:

```bash
pip install -r requirements-dev.txt
pre-commit install
```

The hooks run Ruff and Black locally before each commit, matching the CI lint
and format checks.

## Usage
## Configuration File
You can provide a TOML or JSON config file to specify sources and pipeline options for reproducible runs. Use the `-C` or `--config` option with autograde run:

```bash
autograde run -C path/to/config.toml
```

Example minimal config (TOML):

```toml
[sources]
code = "data/submissions.zip"
reports = "data/reports.zip"
starter = "data/starter.zip"

[run]
output = "data/renamed"
force = false

[diff]
pdf = false  # Set true to enable PDF diff reports
```

This allows you to version-control your grading pipeline settings and rerun with consistent options. Alternative, you can run individual steps of the pipeline with command-line arguments as shown below:

### 1. Rename Submissions
Reconcile code and report downloads, renaming by student name.
```
autograde rename -c <submissions-zip> -r <reports-dir-or-zip> -o <output-dir>
```
**Options:**
- `-c, --code` Path to submissions ZIP
- `-r, --reports` Path to reports directory or ZIP
- `-o, --output` Output directory for renamed submissions
- `--force` Overwrite existing outputs

### 2. Normalise Code Roots
Standardize extracted code roots for downstream testing.
```
autograde normalise -i <renamed-submissions-dir> -s <starter-zip>
```
**Options:**
- `-i, --input` Directory of renamed submissions
- `-s, --starter` Path to starter code ZIP
- `--force` Re-normalise all submissions

### 3. Full Preprocessing Pipeline
Run the end-to-end pipeline with audit trail:
```
autograde run -c <submissions-zip> -r <reports-dir-or-zip> -s <starter-zip>
```
**Options:**
- `-c, --code` Path to submissions ZIP
- `-r, --reports` Path to reports directory or ZIP
- `-s, --starter` Path to starter code ZIP
- `--force` Reprocess all submissions

### Example Commands
```
autograde rename -c data/submissions.zip -r data/reports.zip
autograde normalise -i data/renamed -s data/starter.zip
autograde run -c data/submissions.zip -r data/reports.zip -s data/starter.zip
```

### 4. GitHub Classroom to Blackboard Gradebook
Aggregate pass/fail GitHub Classroom grade exports into a Blackboard upload CSV.
Each `*-grades-*.csv` file counts as one assessed task, and the output grade is
scaled to 100. For example, 3 passes across 5 tasks becomes 60. Students with
no GitHub Classroom submissions are left blank. The command also writes a score
histogram and a CSV of GitHub handles that did not have a roster email address.
```
autograde github-classroom \
  -i data/gh_classroom \
  -t data/gh_classroom/gc_CMP1140-2526_columns_2026-05-06-08-58-42.csv
```
**Options:**
- `-i, --input` Directory containing GitHub Classroom grade CSV exports
- `-t, --template` Blackboard gradebook template CSV to fill
- `-o, --output` Output CSV path (default: `<input>/blackboard_upload.csv`)
- `--grade-column` Template grade column to fill, if auto-detection is ambiguous
- `--student-id-column` Template student ID column to match against
- `--pattern` Glob for GitHub Classroom grade exports (default: `*-grades-*.csv`)
- `--deadline` Optional portfolio deadline for an admin late-mark report; include
  a timezone, e.g. `2026-05-12T17:00:00+01:00`
- `--admin-output` Optional admin CSV path with one row per student and
  per-workshop merit and late-mark columns
- `--submission-timestamp-source` Timestamp source for admin late penalties.
  Defaults to `latest-commit`, which uses `gh api` to read each repository HEAD
  commit timestamp. Use `csv` to fall back to the GitHub Classroom
  `submission_timestamp` column.

Additional outputs are written beside the upload CSV:
- `<output-stem>_summary.json`
- `<output-stem>_histogram.csv`
- `<output-stem>_histogram.svg`
- `<output-stem>_unmatched_handles.csv`
- `<output-stem>_admin_report.csv` when `--deadline` is supplied

## Output & Audit
- Existing submissions are skipped unless `--force` is used
- Only new or changed submissions are processed
- Detailed audit logs are written to `<output>/.autograde/audit/`

## Data Locality & Privacy
All processing is performed locally. No student data is uploaded or shared externally.
