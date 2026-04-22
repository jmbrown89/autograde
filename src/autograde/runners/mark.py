"""Prepare and score local LLM marking inputs from assignment materials and evidence."""

from __future__ import annotations

import csv
import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib import error as urllib_error
from urllib import request as urllib_request

from tqdm import tqdm

_MAX_DIFF_EVIDENCE_FILES = 12
_MAX_DIFF_SNIPPET_CHARS = 4000


@dataclass
class BandDescriptor:
    band: str
    default_mark: int
    descriptor: str


@dataclass
class RubricCriterion:
    id: str
    label: str
    weight_percent: int
    band_descriptors: List[BandDescriptor]


@dataclass
class MarkingMaterials:
    assessment_title: str
    module: str
    learning_outcomes: List[str]
    required_improvements: List[str]
    constraints: List[str]
    stretch_objectives: List[str]
    rubric_criteria: List[RubricCriterion]
    briefing_file: str


@dataclass
class StudentMarkingInput:
    student: str
    output_file: str
    prompt_file: str
    evidence_files: List[str]


@dataclass
class MarkingPreparationSummary:
    submissions_dir: str
    total_students: int
    output_dir: str
    materials_file: str
    results: List[StudentMarkingInput]


@dataclass
class LocalScoringResult:
    student: str
    status: str
    output_file: str
    prompt_file: str
    error: Optional[str]


@dataclass
class LocalScoringSummary:
    submissions_dir: str
    model: str
    total_students: int
    scored_students: int
    errored_students: int
    summary_file: str
    results: List[LocalScoringResult]


@dataclass
class FeedbackResult:
    student: str
    status: str
    output_file: str
    error: Optional[str]


@dataclass
class FeedbackSummary:
    submissions_dir: str
    total_students: int
    generated_students: int
    errored_students: int
    summary_file: str
    results: List[FeedbackResult]


def _read_document(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8")
    if suffix == ".pdf":
        proc = subprocess.run(
            ["pdftotext", str(path), "-"],
            check=True,
            capture_output=True,
            text=True,
        )
        return proc.stdout
    raise ValueError(f"Unsupported marking document format: {path}")


def _clean_lines(text: str) -> List[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "criterion"


def _extract_learning_outcomes(text: str) -> List[str]:
    return re.findall(r"(LO\d+:\s+.+)", text)


def _extract_bullets_after_heading(text: str, heading: str) -> List[str]:
    lines = text.splitlines()
    items: List[str] = []
    capture = False
    for raw in lines:
        line = raw.strip()
        if not line:
            if capture and items:
                break
            continue
        if heading.lower() in line.lower():
            capture = True
            continue
        if capture:
            if line.startswith("•") or line.startswith("-"):
                items.append(line.lstrip("•- ").strip())
            elif re.match(r"^\d+\.", line):
                items.append(line)
            elif items:
                items[-1] = f"{items[-1]} {line}".strip()
            elif re.match(r"^[A-Z][A-Za-z].*:$", line):
                break
    return items


def _extract_assessment_title(lines: List[str]) -> str:
    for i, line in enumerate(lines):
        if "assessment title" in line.lower() and i + 1 < len(lines):
            return lines[i + 1]
    return "Assessment"


def _extract_module(lines: List[str]) -> str:
    for i, line in enumerate(lines):
        if "module code" in line.lower() and i + 1 < len(lines):
            return lines[i + 1]
    return ""


def _extract_rubric_criteria(text: str) -> List[RubricCriterion]:
    normalized = re.sub(r"\s+", " ", text)
    matches = re.findall(r"([A-Z][A-Za-z&/\-\s]+?)\s+\((\d+)%\)", normalized)
    criteria: List[RubricCriterion] = []
    seen: set[str] = set()
    for label, weight in matches:
        label = " ".join(label.split())
        if label.startswith("[LO"):
            continue
        if label.lower().startswith("weighting is"):
            continue
        key = f"{label}:{weight}"
        if key in seen:
            continue
        seen.add(key)
        criteria.append(
            RubricCriterion(
                id=_slugify(label),
                label=label,
                weight_percent=int(weight),
                band_descriptors=[],
            )
        )
    return criteria


def _load_band_descriptors(path: Path) -> List[RubricCriterion]:
    """Load criteria and band descriptors from a CSV file.

    Expected columns: Weight, Criterion, Band, Default mark, Descriptor
    """
    criteria_map: Dict[str, RubricCriterion] = {}
    criterion_order: List[str] = []

    with open(path, encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            crit_id = row["Criterion"].strip()
            weight = float(row["Weight"].strip())
            band = row["Band"].strip()
            default_mark = int(row["Default mark"].strip())
            descriptor = row["Descriptor"].strip().strip('"')

            if crit_id not in criteria_map:
                criteria_map[crit_id] = RubricCriterion(
                    id=_slugify(crit_id),
                    label=crit_id,
                    weight_percent=round(weight * 100),
                    band_descriptors=[],
                )
                criterion_order.append(crit_id)

            criteria_map[crit_id].band_descriptors.append(
                BandDescriptor(
                    band=band,
                    default_mark=default_mark,
                    descriptor=descriptor,
                )
            )

    return [criteria_map[cid] for cid in criterion_order]


def _build_materials(
    briefing_file: Path,
    band_descriptors_file: Optional[Path] = None,
) -> MarkingMaterials:
    briefing_text = _read_document(briefing_file)
    briefing_lines = _clean_lines(briefing_text)

    if band_descriptors_file is not None:
        rubric_criteria = _load_band_descriptors(band_descriptors_file)
    else:
        rubric_criteria = _extract_rubric_criteria(briefing_text)

    return MarkingMaterials(
        assessment_title=_extract_assessment_title(briefing_lines),
        module=_extract_module(briefing_lines),
        learning_outcomes=_extract_learning_outcomes(briefing_text),
        required_improvements=_extract_bullets_after_heading(
            briefing_text, "Required improvements"
        ),
        constraints=_extract_bullets_after_heading(briefing_text, "Constraints"),
        stretch_objectives=_extract_bullets_after_heading(
            briefing_text, "Stretch tasks"
        ),
        rubric_criteria=rubric_criteria,
        briefing_file=str(briefing_file),
    )


def _load_json(path: Path) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _extract_test_summary(student_dir: Path) -> dict:
    from .student_report import _collect_trx_runs  # reuse internal parser locally

    runs = _collect_trx_runs(student_dir)
    successful = [run for run in runs if run.get("status") == "success"]
    total = sum(int(run.get("counters", {}).get("total", 0)) for run in successful)
    failed = sum(int(run.get("counters", {}).get("failed", 0)) for run in successful)
    return {
        "trx_files": [str(Path(run["path"]).relative_to(student_dir)) for run in runs],
        "total_tests": total,
        "failed_tests": failed,
    }


def _build_code_diff_evidence(diff_data: Optional[dict]) -> List[dict]:
    if not diff_data:
        return []

    evidence: List[dict] = []
    for diff in diff_data.get("diffs", [])[:_MAX_DIFF_EVIDENCE_FILES]:
        snippet = str(diff.get("snippet", ""))
        if len(snippet) > _MAX_DIFF_SNIPPET_CHARS:
            snippet = snippet[:_MAX_DIFF_SNIPPET_CHARS].rstrip() + "\n... diff truncated ..."
        evidence.append(
            {
                "path": diff.get("path"),
                "status": diff.get("status"),
                "insertions": diff.get("insertions", 0),
                "deletions": diff.get("deletions", 0),
                "snippet": snippet,
            }
        )
    return evidence


def _build_student_evidence(student_dir: Path) -> dict:
    validate_data = _load_json(student_dir / "validate_results.json")
    diff_data = _load_json(student_dir / "code_diff.json")
    report_path = student_dir / "submission_report.md"

    report_content = None
    if report_path.exists():
        try:
            report_content = report_path.read_text(encoding="utf-8")
        except Exception:
            report_content = None

    evidence = {
        "student": student_dir.name,
        "submission_report": report_content,
        "validate_results": validate_data,
        "code_diff_summary": {
            "changed_files": diff_data.get("changed_files", 0) if diff_data else 0,
            "added_files": diff_data.get("added_files", 0) if diff_data else 0,
            "modified_files": diff_data.get("modified_files", 0) if diff_data else 0,
            "removed_files": diff_data.get("removed_files", 0) if diff_data else 0,
        },
        "code_diff_evidence": _build_code_diff_evidence(diff_data),
        "changed_file_paths": [diff.get("path") for diff in diff_data.get("diffs", [])]
        if diff_data
        else [],
        "tests": _extract_test_summary(student_dir),
    }
    return evidence


def _build_prompt(materials: MarkingMaterials, evidence: dict) -> str:
    prompt = {
        "task": (
            "Assess this submission against the supplied rubric. "
            "Score each criterion separately, cite evidence from the supplied "
            "artifacts, and return structured JSON only."
        ),
        "assessment": asdict(materials),
        "submission_evidence": evidence,
        "required_output_schema": {
            "student": "string",
            "criteria": [
                {
                    "id": "criterion id",
                    "label": "criterion label",
                    "max_marks": "integer",
                    "awarded_marks": "integer",
                    "band": "string",
                    "judgement": "short paragraph",
                    "evidence": [
                        {
                            "source": "artifact file",
                            "quote_or_fact": "specific evidence",
                        }
                    ],
                    "feedback_points": ["bullet point", "bullet point"],
                    "confidence": "0-1 float",
                    "needs_human_review": "boolean",
                }
            ],
            "totals": {"awarded_marks": "integer", "max_marks": "integer"},
            "overall_feedback": {
                "summary": "short paragraph",
                "strengths": ["bullet point"],
                "improvements": ["bullet point"],
            },
            "needs_human_review": "boolean",
        },
    }
    return json.dumps(prompt, indent=2)


def _build_required_output_template(materials: MarkingMaterials, student: str) -> dict:
    criteria = []
    for criterion in materials.rubric_criteria:
        criteria.append(
            {
                "id": criterion.id,
                "label": criterion.label,
                "weight_percent": criterion.weight_percent,
                "max_marks": 100,
                "awarded_marks": 0,
                "band": "",
                "judgement": "",
                "evidence": [
                    {
                        "source": "",
                        "quote_or_fact": "",
                    }
                ],
                "feedback_points": [""],
                "confidence": 0.0,
                "needs_human_review": False,
            }
        )

    return {
        "student": student,
        "criteria": criteria,
        "totals": {
            "awarded_marks": 0,
            "max_marks": 100,
        },
        "overall_feedback": {
            "summary": "",
            "strengths": [""],
            "improvements": [""],
        },
        "needs_human_review": False,
    }


def _extract_json_object(text: str) -> dict:
    text = text.strip()
    if text.startswith("{") and text.endswith("}"):
        return json.loads(text)

    start = text.find("{")
    if start == -1:
        raise ValueError("No JSON object found in model output")

    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start : i + 1])
    raise ValueError("Incomplete JSON object in model output")


def _strip_terminal_escapes(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b\][^\x07]*(\x07|\x1b\\)", "", text)
    text = re.sub(r"\x1b[@-_]", "", text)
    text = re.sub(r"[\u2800-\u28ff]", "", text)
    text = text.replace("\r", "\n")
    text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    return text


def _validate_marking_output(payload: dict) -> None:
    required_top = {"student", "criteria", "totals", "overall_feedback", "needs_human_review"}
    missing = sorted(required_top.difference(payload))
    if missing:
        raise ValueError(f"Missing required output fields: {', '.join(missing)}")
    if not isinstance(payload.get("criteria"), list):
        raise ValueError("'criteria' must be a list")


def _build_marking_output_schema(materials: MarkingMaterials, student: str) -> dict:
    criterion_item_schema = {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "label": {"type": "string"},
            "weight_percent": {"type": "integer"},
            "max_marks": {"type": "integer", "const": 100},
            "awarded_marks": {"type": "integer"},
            "band": {"type": "string"},
            "judgement": {"type": "string"},
            "evidence": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "quote_or_fact": {"type": "string"},
                    },
                    "required": ["source", "quote_or_fact"],
                    "additionalProperties": False,
                },
            },
            "feedback_points": {
                "type": "array",
                "items": {"type": "string"},
            },
            "confidence": {"type": "number"},
            "needs_human_review": {"type": "boolean"},
        },
        "required": [
            "id",
            "label",
            "weight_percent",
            "max_marks",
            "awarded_marks",
            "band",
            "judgement",
            "evidence",
            "feedback_points",
            "confidence",
            "needs_human_review",
        ],
        "additionalProperties": False,
    }

    # Build per-position schemas so each criterion slot is locked to its
    # specific id, label, and weight via const constraints.
    prefix_items = []
    for criterion in materials.rubric_criteria:
        item = json.loads(json.dumps(criterion_item_schema))
        item["properties"]["id"] = {"type": "string", "const": criterion.id}
        item["properties"]["label"] = {"type": "string", "const": criterion.label}
        item["properties"]["weight_percent"] = {
            "type": "integer",
            "const": criterion.weight_percent,
        }
        prefix_items.append(item)

    return {
        "type": "object",
        "properties": {
            "student": {"type": "string", "const": student},
            "criteria": {
                "type": "array",
                "minItems": len(materials.rubric_criteria),
                "maxItems": len(materials.rubric_criteria),
                "prefixItems": prefix_items,
            },
            "totals": {
                "type": "object",
                "properties": {
                    "awarded_marks": {"type": "integer"},
                    "max_marks": {"type": "integer", "const": 100},
                },
                "required": ["awarded_marks", "max_marks"],
                "additionalProperties": False,
            },
            "overall_feedback": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
                    "strengths": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "improvements": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["summary", "strengths", "improvements"],
                "additionalProperties": False,
            },
            "needs_human_review": {"type": "boolean"},
        },
        "required": [
            "student",
            "criteria",
            "totals",
            "overall_feedback",
            "needs_human_review",
        ],
        "additionalProperties": False,
    }


def _build_scoring_prompt(prompt_payload: dict) -> str:
    assessment = prompt_payload.get("assessment", {})
    evidence = prompt_payload.get("submission_evidence", {})
    student = str(evidence.get("student", "student"))
    criteria = assessment.get("rubric_criteria", [])
    template = _build_required_output_template(
        MarkingMaterials(
            assessment_title=str(assessment.get("assessment_title", "")),
            module=str(assessment.get("module", "")),
            learning_outcomes=list(assessment.get("learning_outcomes", [])),
            required_improvements=list(assessment.get("required_improvements", [])),
            constraints=list(assessment.get("constraints", [])),
            stretch_objectives=list(assessment.get("stretch_objectives", [])),
            rubric_criteria=[
                RubricCriterion(
                    id=str(item.get("id", "")),
                    label=str(item.get("label", "")),
                    weight_percent=int(item.get("weight_percent", 0) or 0),
                    band_descriptors=[
                        BandDescriptor(
                            band=str(bd.get("band", "")),
                            default_mark=int(bd.get("default_mark", 0) or 0),
                            descriptor=str(bd.get("descriptor", "")),
                        )
                        for bd in item.get("band_descriptors", [])
                    ],
                )
                for item in criteria
            ],
            briefing_file=str(assessment.get("briefing_file", "")),
        ),
        student=student,
    )

    # Build band descriptor reference for the prompt
    band_ref_lines: List[str] = []
    for item in criteria:
        descriptors = item.get("band_descriptors", [])
        if descriptors:
            band_ref_lines.append(f"\n{item.get('label', item.get('id', ''))} (weight: {item.get('weight_percent', 0)}%):")
            for bd in descriptors:
                band_ref_lines.append(
                    f"  - {bd.get('band', '')}: default {bd.get('default_mark', '')} — {bd.get('descriptor', '')}"
                )
    band_ref = "\n".join(band_ref_lines) if band_ref_lines else ""

    band_instructions = ""
    if band_ref:
        band_instructions = (
            "BAND DESCRIPTORS:\n"
            "Use the following band descriptors to calibrate your scoring. "
            "Pick the band whose descriptor best matches the evidence, "
            "then award the default mark for that band. "
            "Only deviate from the default mark if the evidence clearly places the work "
            "between two adjacent bands — in that case award a mark between the two defaults. "
            "Do NOT award marks above the Exceptional default (85) unless the work is flawless.\n"
            f"{band_ref}\n\n"
        )

    return (
        "You are marking a university programming assignment locally.\n"
        "Return one JSON object only. Do not wrap the JSON in markdown fences.\n"
        "Do not include any commentary before or after the JSON.\n"
        "Do not invent a new schema. Use exactly the top-level fields and criterion ids shown below.\n"
        "Every criterion must include evidence grounded in the supplied artifacts.\n"
        "If evidence is weak, still return the same JSON structure and set needs_human_review accordingly.\n\n"
        "SCORING INSTRUCTIONS:\n"
        "- Score each criterion out of 100 (awarded_marks must be 0-100).\n"
        "- Each criterion has a weight_percent indicating its share of the overall mark.\n"
        "- totals.awarded_marks is the weighted average: sum(awarded_marks * weight_percent) / sum(weight_percent), rounded to the nearest integer.\n"
        "- totals.max_marks is always 100.\n"
        "- The 'band' field must be set to the name of the matching band from the descriptors below.\n\n"
        f"{band_instructions}"
        "Required top-level keys:\n"
        '- "student"\n'
        '- "criteria"\n'
        '- "totals"\n'
        '- "overall_feedback"\n'
        '- "needs_human_review"\n\n'
        "Required criterion ids:\n"
        f"{json.dumps([item.get('id') for item in criteria], indent=2)}\n\n"
        "Fill in this exact JSON template shape:\n"
        f"{json.dumps(template, indent=2)}\n\n"
        "Assessment and submission evidence:\n"
        f"{json.dumps(prompt_payload, indent=2)}"
    )


def _call_ollama_chat(
    *,
    model: str,
    prompt_text: str,
    schema: dict,
    ollama_host: str = "http://127.0.0.1:11434",
) -> tuple[str, str, str]:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt_text}],
        "stream": False,
        "format": schema,
        "options": {"temperature": 0},
    }
    body_bytes = json.dumps(body).encode("utf-8")
    req = urllib_request.Request(
        f"{ollama_host.rstrip('/')}/api/chat",
        data=body_bytes,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib_request.urlopen(req) as response:
            raw_response = response.read().decode("utf-8")
    except urllib_error.HTTPError as exc:
        raw_error = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Ollama API error {exc.code}: {raw_error.strip() or exc.reason}"
        ) from exc
    except urllib_error.URLError as exc:
        raise RuntimeError(f"Unable to reach local Ollama API: {exc.reason}") from exc

    envelope = json.loads(raw_response)
    message = envelope.get("message", {})
    content = message.get("content")
    if not isinstance(content, str):
        raise ValueError("Ollama API response missing message.content")
    return content, raw_response, ""


def _recompute_weighted_total(payload: dict) -> None:
    """Recompute totals.awarded_marks as the weighted average of per-criterion scores."""
    criteria = payload.get("criteria", [])
    total_weight = sum(int(c.get("weight_percent", 0) or 0) for c in criteria)
    if total_weight > 0:
        weighted_sum = sum(
            int(c.get("awarded_marks", 0) or 0) * int(c.get("weight_percent", 0) or 0)
            for c in criteria
        )
        payload.setdefault("totals", {})["awarded_marks"] = round(weighted_sum / total_weight)
    payload.setdefault("totals", {})["max_marks"] = 100


def _criterion_sort_key(criterion: dict) -> tuple[int, str]:
    return (-(int(criterion.get("weight_percent", 0) or 0)), str(criterion.get("id", "")))


def _render_feedback_markdown(student: str, payload: dict) -> str:
    lines: List[str] = [f"# Feedback Report: {student}", ""]

    totals = payload.get("totals", {})
    lines.append("## Overall")
    lines.append("")
    lines.append(
        f"- Mark: {totals.get('awarded_marks', '-')}/{totals.get('max_marks', '-')}"
    )
    lines.append(
        f"- Human review required: {'Yes' if payload.get('needs_human_review') else 'No'}"
    )
    lines.append("")

    overall = payload.get("overall_feedback", {})
    if overall.get("summary"):
        lines.append(overall["summary"])
        lines.append("")

    strengths = overall.get("strengths", [])
    if strengths:
        lines.append("## Strengths")
        lines.append("")
        for item in strengths:
            lines.append(f"- {item}")
        lines.append("")

    improvements = overall.get("improvements", [])
    if improvements:
        lines.append("## Improvements")
        lines.append("")
        for item in improvements:
            lines.append(f"- {item}")
        lines.append("")

    criteria = sorted(payload.get("criteria", []), key=_criterion_sort_key)
    if criteria:
        lines.append("## Criteria")
        lines.append("")
        for criterion in criteria:
            lines.append(
                f"### {criterion.get('label', criterion.get('id', 'criterion'))}"
            )
            weight = criterion.get('weight_percent', '')
            weight_str = f" (weight: {weight}%)" if weight else ""
            lines.append(
                f"- Mark: {criterion.get('awarded_marks', '-')}/100{weight_str}"
            )
            lines.append(f"- Band: {criterion.get('band', '-')}")
            if criterion.get("confidence") is not None:
                lines.append(f"- Confidence: {criterion.get('confidence')}")
            if criterion.get("needs_human_review") is not None:
                lines.append(
                    f"- Human review: {'Yes' if criterion.get('needs_human_review') else 'No'}"
                )
            if criterion.get("judgement"):
                lines.append("")
                lines.append(str(criterion["judgement"]).strip())
            feedback_points = criterion.get("feedback_points", [])
            if feedback_points:
                lines.append("")
                for item in feedback_points:
                    lines.append(f"- {item}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def prepare_marking_inputs(
    submissions_dir: str,
    briefing_file: str,
    band_descriptors_file: str,
    output_dir: Optional[str] = None,
    limit: Optional[int] = None,
) -> MarkingPreparationSummary:
    submissions_path = Path(submissions_dir)
    if not submissions_path.is_dir():
        raise FileNotFoundError(f"Submissions directory not found: {submissions_path}")

    briefing_path = Path(briefing_file)
    descriptors_path = Path(band_descriptors_file)
    if not briefing_path.exists():
        raise FileNotFoundError(f"Briefing file not found: {briefing_path}")
    if not descriptors_path.exists():
        raise FileNotFoundError(f"Band descriptors file not found: {descriptors_path}")

    mark_output_dir = Path(output_dir) if output_dir else submissions_path / ".autograde" / "marking"
    mark_output_dir.mkdir(parents=True, exist_ok=True)

    materials = _build_materials(briefing_path, descriptors_path)
    materials_file = mark_output_dir / "marking_materials.json"
    materials_file.write_text(json.dumps(asdict(materials), indent=2), encoding="utf-8")

    student_dirs = sorted(
        d for d in submissions_path.iterdir() if d.is_dir() and not d.name.startswith(".")
    )
    if limit is not None:
        student_dirs = student_dirs[:limit]

    results: List[StudentMarkingInput] = []
    for student_dir in student_dirs:
        student_output_dir = student_dir / "marking"
        student_output_dir.mkdir(exist_ok=True)

        evidence = _build_student_evidence(student_dir)
        payload = {
            "assessment": asdict(materials),
            "submission_evidence": evidence,
        }

        input_file = student_output_dir / "llm_marking_input.json"
        prompt_file = student_output_dir / "llm_marking_prompt.json"
        input_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        prompt_file.write_text(_build_prompt(materials, evidence), encoding="utf-8")

        evidence_files = [
            file
            for file in [
                str(student_dir / "submission_report.md")
                if (student_dir / "submission_report.md").exists()
                else None,
                str(student_dir / "validate_results.json")
                if (student_dir / "validate_results.json").exists()
                else None,
                str(student_dir / "code_diff.json")
                if (student_dir / "code_diff.json").exists()
                else None,
            ]
            if file is not None
        ]
        results.append(
            StudentMarkingInput(
                student=student_dir.name,
                output_file=str(input_file),
                prompt_file=str(prompt_file),
                evidence_files=evidence_files,
            )
        )

    summary = MarkingPreparationSummary(
        submissions_dir=str(submissions_path),
        total_students=len(results),
        output_dir=str(mark_output_dir),
        materials_file=str(materials_file),
        results=results,
    )
    summary_path = mark_output_dir / "marking_preparation_summary.json"
    summary_path.write_text(json.dumps(asdict(summary), indent=2), encoding="utf-8")
    return summary


def score_marking_inputs_locally(
    submissions_dir: str,
    model: str,
    limit: Optional[int] = None,
    force: bool = False,
    ollama_host: str = "http://127.0.0.1:11434",
) -> LocalScoringSummary:
    submissions_path = Path(submissions_dir)
    if not submissions_path.is_dir():
        raise FileNotFoundError(f"Submissions directory not found: {submissions_path}")

    student_dirs = sorted(
        d for d in submissions_path.iterdir() if d.is_dir() and not d.name.startswith(".")
    )
    if limit is not None:
        student_dirs = student_dirs[:limit]

    results: List[LocalScoringResult] = []
    scored = 0
    errored = 0

    progress = tqdm(student_dirs, desc="Scoring locally", unit="student")
    for student_dir in progress:
        progress.set_postfix_str(student_dir.name)
        input_file = student_dir / "marking" / "llm_marking_input.json"
        prompt_file = student_dir / "marking" / "llm_marking_prompt.json"
        output_file = student_dir / "marking" / "llm_marking.json"
        raw_output_file = student_dir / "marking" / "llm_marking_raw_output.txt"
        raw_error_file = student_dir / "marking" / "llm_marking_raw_error.txt"
        proc = None

        if not input_file.exists():
            tqdm.write(
                f"[score-local] {student_dir.name}: marking input not found; run `autograde mark` first."
            )
            results.append(
                LocalScoringResult(
                    student=student_dir.name,
                    status="error",
                    output_file=str(output_file),
                    prompt_file=str(prompt_file),
                    error="Marking input not found; run `autograde mark` first.",
                )
            )
            errored += 1
            continue

        if output_file.exists() and not force:
            tqdm.write(f"[score-local] {student_dir.name}: skipping existing output")
            results.append(
                LocalScoringResult(
                    student=student_dir.name,
                    status="skipped-existing",
                    output_file=str(output_file),
                    prompt_file=str(prompt_file),
                    error=None,
                )
            )
            continue

        try:
            tqdm.write(f"[score-local] {student_dir.name}: running {model}")
            prompt_payload = json.loads(input_file.read_text(encoding="utf-8"))
            prompt_text = _build_scoring_prompt(prompt_payload)
            assessment = prompt_payload.get("assessment", {})
            materials = MarkingMaterials(
                assessment_title=str(assessment.get("assessment_title", "")),
                module=str(assessment.get("module", "")),
                learning_outcomes=list(assessment.get("learning_outcomes", [])),
                required_improvements=list(assessment.get("required_improvements", [])),
                constraints=list(assessment.get("constraints", [])),
                stretch_objectives=list(assessment.get("stretch_objectives", [])),
                rubric_criteria=[
                    RubricCriterion(
                        id=str(item.get("id", "")),
                        label=str(item.get("label", "")),
                        weight_percent=int(item.get("weight_percent", 0) or 0),
                        band_descriptors=[
                            BandDescriptor(
                                band=str(bd.get("band", "")),
                                default_mark=int(bd.get("default_mark", 0) or 0),
                                descriptor=str(bd.get("descriptor", "")),
                            )
                            for bd in item.get("band_descriptors", [])
                        ],
                    )
                    for item in assessment.get("rubric_criteria", [])
                ],
                briefing_file=str(assessment.get("briefing_file", "")),
            )
            schema = _build_marking_output_schema(
                materials,
                str(prompt_payload.get("submission_evidence", {}).get("student", student_dir.name)),
            )
            response_text, raw_response, raw_error = _call_ollama_chat(
                model=model,
                prompt_text=prompt_text,
                schema=schema,
                ollama_host=ollama_host,
            )
            raw_output_file.write_text(raw_response, encoding="utf-8")
            raw_error_file.write_text(
                _strip_terminal_escapes(raw_error),
                encoding="utf-8",
            )
            payload = _extract_json_object(response_text)
            _validate_marking_output(payload)
            _recompute_weighted_total(payload)
            output_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            results.append(
                LocalScoringResult(
                    student=student_dir.name,
                    status="success",
                    output_file=str(output_file),
                    prompt_file=str(prompt_file),
                    error=None,
                )
            )
            scored += 1
        except Exception as exc:
            errored += 1
            if proc is not None:
                raw_output_file.write_text(
                    getattr(proc, "stdout", "") or "",
                    encoding="utf-8",
                )
                raw_error_file.write_text(
                    _strip_terminal_escapes(getattr(proc, "stderr", "") or ""),
                    encoding="utf-8",
                )
            elif not raw_error_file.exists():
                raw_error_file.write_text(str(exc), encoding="utf-8")
            tqdm.write(f"[score-local] {student_dir.name}: error: {exc}")
            results.append(
                LocalScoringResult(
                    student=student_dir.name,
                    status="error",
                    output_file=str(output_file),
                    prompt_file=str(prompt_file),
                    error=str(exc),
                )
            )

    summary_file = submissions_path / ".autograde" / "marking" / "local_scoring_summary.json"
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    summary = LocalScoringSummary(
        submissions_dir=str(submissions_path),
        model=model,
        total_students=len(student_dirs),
        scored_students=scored,
        errored_students=errored,
        summary_file=str(summary_file),
        results=results,
    )
    summary_file.write_text(json.dumps(asdict(summary), indent=2), encoding="utf-8")
    return summary


def generate_feedback_from_marking(
    submissions_dir: str,
    limit: Optional[int] = None,
    force: bool = False,
) -> FeedbackSummary:
    submissions_path = Path(submissions_dir)
    if not submissions_path.is_dir():
        raise FileNotFoundError(f"Submissions directory not found: {submissions_path}")

    student_dirs = sorted(
        d for d in submissions_path.iterdir() if d.is_dir() and not d.name.startswith(".")
    )
    if limit is not None:
        student_dirs = student_dirs[:limit]

    generated = 0
    errored = 0
    results: List[FeedbackResult] = []

    for student_dir in student_dirs:
        marking_file = student_dir / "marking" / "llm_marking.json"
        feedback_file = student_dir / "marking" / "feedback.md"

        if feedback_file.exists() and not force:
            results.append(
                FeedbackResult(
                    student=student_dir.name,
                    status="skipped-existing",
                    output_file=str(feedback_file),
                    error=None,
                )
            )
            continue

        if not marking_file.exists():
            errored += 1
            results.append(
                FeedbackResult(
                    student=student_dir.name,
                    status="error",
                    output_file=str(feedback_file),
                    error="llm_marking.json not found; run score-local first.",
                )
            )
            continue

        try:
            payload = json.loads(marking_file.read_text(encoding="utf-8"))
            feedback_file.write_text(
                _render_feedback_markdown(student_dir.name, payload),
                encoding="utf-8",
            )
            generated += 1
            results.append(
                FeedbackResult(
                    student=student_dir.name,
                    status="success",
                    output_file=str(feedback_file),
                    error=None,
                )
            )
        except Exception as exc:
            errored += 1
            results.append(
                FeedbackResult(
                    student=student_dir.name,
                    status="error",
                    output_file=str(feedback_file),
                    error=str(exc),
                )
            )

    summary_file = submissions_path / ".autograde" / "marking" / "feedback_summary.json"
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    summary = FeedbackSummary(
        submissions_dir=str(submissions_path),
        total_students=len(student_dirs),
        generated_students=generated,
        errored_students=errored,
        summary_file=str(summary_file),
        results=results,
    )
    summary_file.write_text(json.dumps(asdict(summary), indent=2), encoding="utf-8")
    return summary
