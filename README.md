# autograde

Tools for processing Blackboard bulk downloads locally.

Current focus:
- reconciling code and report bulk downloads by student name,
- preparing submissions for downstream normalization/testing workflows.

## Prerequisites

- Python 3.8+
- A local virtual environment

## Quick Start

1. Create and activate a virtual environment.
2. Install in editable mode:

```bash
pip install -e .
```

3. Run the rename workflow:

```bash
autograde rename -c <submissions-zip> -r <reports-dir-or-zip> -o <output-dir>
```

4. Normalise extracted code roots:

```bash
autograde normalise -i <renamed-submissions-dir> -s <starter-zip>
```

5. Run the end-to-end preprocessing pipeline with audit trail:

```bash
autograde run -c <submissions-zip> -r <reports-dir-or-zip> -s <starter-zip>
```

Pipeline default behavior:
- existing submissions are skipped during rename,
- only newly processed submissions are normalised,
- a detailed audit JSON is written to `<output>/.autograde/audit/`.

Use `--force` to reprocess all submissions.

Examples:

```bash
autograde rename -c data/submissions.zip -r data/reports.zip
autograde rename --code data/submissions.zip --reports data/reports/ -o data/renamed
autograde normalise -i data/code_renamed -s data/CMP1140-LeaderboardStarter-master.zip
autograde run -c data/code.zip -r data/reports.zip -s data/CMP1140-LeaderboardStarter-master.zip
```

## Data Locality

All processing is local to your machine. The tool does not upload student data.

