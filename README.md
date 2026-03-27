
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

## Output & Audit
- Existing submissions are skipped unless `--force` is used
- Only new or changed submissions are processed
- Detailed audit logs are written to `<output>/.autograde/audit/`

## Data Locality & Privacy
All processing is performed locally. No student data is uploaded or shared externally.

