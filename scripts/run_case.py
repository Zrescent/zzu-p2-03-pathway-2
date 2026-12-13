#!/usr/bin/env python3
"""Portable two-stage case runner for the biological_mechanism_pathway Skill."""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from pathway_core import (  # noqa: E402
    SpecError,
    audit_exports,
    audit_svg,
    dump_json,
    evidence_map,
    export_svg,
    load_json,
    normalize_spec,
    render_svg,
    sha256_file,
    validate_sources,
)

MAIN_FILES = ["pathway.svg", "pathway.png", "pathway.pdf", "mechanism.json", "evidence_map.json", "source_manifest.json", "export_checks.json", "changes.json"]
TEXT_SUFFIXES = {".md", ".txt", ".csv", ".tsv", ".json", ".xml", ".html", ".htm"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def file_records(output: Path, names: list[str]) -> list[dict[str, Any]]:
    records = []
    for name in names:
        path = output / name
        if path.is_file():
            records.append({"path": name.replace(os.sep, "/"), "bytes": path.stat().st_size, "sha256": sha256_file(path)})
    return records


def base_result(case: dict[str, Any], status: str) -> dict[str, Any]:
    return {
        "case_id": case.get("case_id"),
        "output_contract": case.get("output_contract"),
        "status": status,
        "updated_at": utc_now(),
        "main_results": [],
        "files": [],
        "sources": [],
        "limitations": [],
        "uncertainties": [],
        "version": None,
        "changes": [],
        "human_confirmation": [],
    }


def read_case(input_dir: Path) -> tuple[dict[str, Any], str]:
    case_path = input_dir / "case.json"
    task_path = input_dir / "task.md"
    case = load_json(case_path)
    if not isinstance(case, dict):
        raise SpecError("INVALID_CASE", "case.json must contain a JSON object")
    for field in ("case_id", "output_contract"):
        if field not in case:
            raise SpecError("MISSING_CASE_FIELD", f"case.json is missing required field: {field}")
    try:
        task = task_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise SpecError("MISSING_FILE", f"Required file not found: {task_path}") from exc
    except UnicodeDecodeError as exc:
        raise SpecError("NOT_UTF8", f"task.md is not valid UTF-8: {task_path}") from exc
    if not task.strip():
        raise SpecError("EMPTY_TASK", "task.md is empty")
    return case, task


def safe_source_name(source_id: str, relative: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(relative).name).strip("._") or "material"
    return f"{source_id}_{cleaned}"


def extract_pdf_text(source: Path, destination: Path) -> tuple[str, str]:
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(str(source)) as document:
            text = "\n\n".join(f"--- PAGE {index + 1} ---\n{page.get_text()}" for index, page in enumerate(document))
        destination.write_text(text, encoding="utf-8")
        return ("extracted", "PyMuPDF")
    except ImportError:
        executable = shutil.which("pdftotext")
        if not executable:
            return ("text_extraction_unavailable", "Install PyMuPDF or provide pdftotext")
        completed = subprocess.run([executable, "-layout", str(source), str(destination)], check=False)
        return ("extracted", "pdftotext") if completed.returncode == 0 else ("text_extraction_failed", f"pdftotext exit {completed.returncode}")
    except Exception as exc:
        return ("text_extraction_failed", f"{type(exc).__name__}: {exc}")


def extract_text(source: Path, destination: Path) -> tuple[str, str]:
    suffix = source.suffix.lower()
    if suffix == ".pdf":
        return extract_pdf_text(source, destination)
    if suffix in TEXT_SUFFIXES:
        try:
            destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            return ("extracted", "UTF-8 text")
        except UnicodeDecodeError:
            return ("text_extraction_failed", "Not UTF-8; convert a working copy without altering the original")
    if suffix == ".docx":
        try:
            import zipfile
            import xml.etree.ElementTree as ET
            with zipfile.ZipFile(source) as archive:
                root = ET.fromstring(archive.read("word/document.xml"))
            paragraphs = []
            for paragraph in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
                paragraphs.append("".join(node.text or "" for node in paragraph.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")))
            destination.write_text("\n".join(paragraphs), encoding="utf-8")
            return ("extracted", "DOCX document.xml")
        except Exception as exc:
            return ("text_extraction_failed", f"{type(exc).__name__}: {exc}")
    return ("not_text_extractable", "Image or unsupported format; inspect manually and record precise locator")


def prepare_inputs(input_dir: Path, work: Path, output: Path) -> tuple[dict[str, Any], str, dict[str, Any]]:
    case, task = read_case(input_dir)
    (work / "sources").mkdir(parents=True, exist_ok=True)
    (work / "text").mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    (work / "task.md").write_text(task, encoding="utf-8")
    dump_json(work / "case.json", case)
    materials = sorted(
        [p for p in input_dir.rglob("*") if p.is_file() and not p.is_symlink() and p.name not in {"case.json", "task.md"}],
        key=lambda p: p.relative_to(input_dir).as_posix().casefold(),
    )
    records = []
    checklist = ["# Evidence checklist", "", f"case_id: {case['case_id']}", "", "Confirm task scope, prohibited changes, output_contract, original terminology, entity levels, species, compartments, direction, branches, feedback, and uncertainty before drawing.", ""]
    for index, source in enumerate(materials, 1):
        source_id = f"SRC{index:03d}"
        relative = source.relative_to(input_dir).as_posix()
        copied = work / "sources" / safe_source_name(source_id, relative)
        shutil.copy2(source, copied)
        source_hash = sha256_file(source)
        immutable_copy = work / "source_versions" / f"{source_hash[:16]}_{safe_source_name(source_id, relative)}"
        immutable_copy.parent.mkdir(parents=True, exist_ok=True)
        if not immutable_copy.exists():
            shutil.copy2(source, immutable_copy)
        text_path = work / "text" / f"{source_id}.txt"
        extraction_status, extraction_detail = extract_text(copied, text_path)
        records.append({
            "source_id": source_id,
            "original_path": str(source),
            "relative_input_path": relative,
            "work_copy": str(copied),
            "immutable_work_copy": str(immutable_copy),
            "text_copy": str(text_path) if text_path.is_file() else None,
            "bytes": source.stat().st_size,
            "sha256": source_hash,
            "text_extraction_status": extraction_status,
            "text_extraction_detail": extraction_detail,
        })
        checklist.extend([f"## {source_id}: {relative}", "", f"- SHA-256: `{records[-1]['sha256']}`", f"- Text extraction: {extraction_status} ({extraction_detail})", "- Evidence locator and verbatim support: pending", "- Primary or secondary source: pending", ""])
    manifest = {"created_at": utc_now(), "input_root": str(input_dir), "work_root": str(work), "sources": records, "source_count": len(records)}
    dump_json(work / "source_manifest.json", manifest)
    dump_json(output / "source_manifest.json", manifest)
    (work / "evidence_checklist.md").write_text("\n".join(checklist) + "\n", encoding="utf-8")
    template = work / "mechanism.template.json"
    if not template.exists():
        dump_json(template, {
            "title": "Replace with a source-supported title",
            "synthetic": False,
            "compartments": [],
            "entities": [],
            "relations": [],
            "evidence": [],
            "limitations": [],
            "notes": [],
            "changes": [],
            "contract_confirmations": [],
        })
    return case, task, manifest


def flatten_contract(value: Any, prefix: str = "") -> list[tuple[str, Any]]:
    if isinstance(value, dict) and value:
        rows = []
        for key, item in value.items():
            rows.extend(flatten_contract(item, f"{prefix}/{key}"))
        return rows
    if isinstance(value, list) and value:
        rows = []
        for index, item in enumerate(value):
            rows.extend(flatten_contract(item, f"{prefix}/{index}"))
        return rows
    return [(prefix or "/", value)]


def assess_contract(contract: Any, output: Path, confirmations: list[Any]) -> list[dict[str, Any]]:
    confirmed = {str(x.get("path")): x for x in confirmations if isinstance(x, dict) and x.get("path")}
    rows = []
    for path, value in flatten_contract(contract):
        haystack = (path + " " + str(value)).lower()
        item = {"path": path, "requirement": value, "status": "review_required", "evidence": None}
        if path in confirmed:
            item.update({"status": "human_confirmed", "evidence": confirmed[path].get("evidence"), "note": confirmed[path].get("note", "")})
        elif "svg" in haystack and (output / "pathway.svg").is_file():
            item.update({"status": "verified", "evidence": "pathway.svg"})
        elif "png" in haystack and (output / "pathway.png").is_file():
            item.update({"status": "verified", "evidence": "pathway.png"})
        elif "pdf" in haystack and (output / "pathway.pdf").is_file():
            item.update({"status": "verified", "evidence": "pathway.pdf"})
        elif any(word in haystack for word in ("evidence", "source", "citation", "来源", "证据")) and (output / "evidence_map.json").is_file():
            item.update({"status": "verified", "evidence": "evidence_map.json"})
        elif any(word in haystack for word in ("title", "description", "case_id", "题名", "描述")):
            item["status"] = "recorded"
        rows.append(item)
    return rows


def write_failure(output: Path, case: dict[str, Any], status: str, error: Exception, stage: str) -> None:
    result = base_result(case, status)
    discovered_sources = []
    manifest_path = output / "source_manifest.json"
    if manifest_path.is_file():
        try:
            discovered_sources = load_json(manifest_path).get("sources", [])
        except Exception:
            discovered_sources = []
    result.update({
        "stage": stage,
        "error": {"type": type(error).__name__, "code": getattr(error, "code", None), "message": str(error), "details": getattr(error, "details", None)},
        "files": file_records(output, ["source_manifest.json"]),
        "sources": discovered_sources,
        "limitations": ["No new pathway was rendered in this attempt; inspect the error and preserve any earlier version."],
    })
    dump_json(output / "result.json", result)


def command_prepare(args: argparse.Namespace) -> int:
    input_dir, work, output = Path(args.input).resolve(), Path(args.work).resolve(), Path(args.output).resolve()
    case: dict[str, Any] = {}
    try:
        case, _, manifest = prepare_inputs(input_dir, work, output)
        result = base_result(case, "partial" if manifest["source_count"] else "needs_input")
        result.update({
            "stage": "prepared",
            "files": file_records(output, ["source_manifest.json"]),
            "sources": manifest["sources"],
            "limitations": [] if manifest["source_count"] else ["No source materials were found; mechanism extraction and drawing are blocked."],
            "human_confirmation": ["Read task.md and every source; create mechanism.json with evidence locators before rendering."],
            "next_action": "Create /app/work/mechanism.json, then invoke the render subcommand with --spec.",
        })
        dump_json(output / "result.json", result)
        print(json.dumps({"status": result["status"], "sources": manifest["source_count"], "result": str(output / "result.json")}, ensure_ascii=False))
        return 0
    except Exception as exc:
        write_failure(output, case, "failed", exc, "prepare")
        print(f"prepare failed: {exc}", file=sys.stderr)
        return 2


def next_version(output: Path) -> tuple[str, int]:
    versions = output / "versions"
    existing = []
    if versions.is_dir():
        for path in versions.iterdir():
            match = re.fullmatch(r"v(\d{3})", path.name)
            if match and path.is_dir():
                existing.append(int(match.group(1)))
    number = max(existing, default=0) + 1
    return f"v{number:03d}", number


def change_entry(output: Path, spec: dict[str, Any], version: str, summary: str) -> dict[str, Any]:
    previous_path = output / "mechanism.json"
    previous_text = previous_path.read_text(encoding="utf-8").splitlines() if previous_path.is_file() else []
    current_text = (json.dumps(spec, ensure_ascii=False, indent=2) + "\n").splitlines()
    diff = "\n".join(difflib.unified_diff(previous_text, current_text, fromfile="previous/mechanism.json", tofile=f"{version}/mechanism.json", lineterm=""))
    previous_version = None
    changes_path = output / "changes.json"
    if changes_path.is_file():
        try:
            previous_versions = load_json(changes_path).get("versions", [])
            if previous_versions:
                previous_version = previous_versions[-1]["version"]
        except Exception:
            previous_version = None
    return {
        "version": version,
        "timestamp": utc_now(),
        "summary": summary,
        "previous_version": previous_version,
        "before": f"versions/{previous_version}/mechanism.json" if previous_version else None,
        "after": f"versions/{version}/mechanism.json",
        "rollback": f"Copy versions/{previous_version}/mechanism.json to a new working specification and render a new version; never overwrite history." if previous_version else "Initial version; no earlier rendered state.",
        "declared_changes": spec.get("changes", []),
        "diff": diff,
        "unchanged_scope": "All objects not shown as added or removed in the diff remain unchanged; source files are read-only inputs.",
    }


def archive_version(output: Path, version: str) -> None:
    destination = output / "versions" / version
    destination.mkdir(parents=True, exist_ok=False)
    for name in ["pathway.svg", "pathway.png", "pathway.pdf", "mechanism.json", "evidence_map.json", "source_manifest.json", "export_checks.json"]:
        shutil.copy2(output / name, destination / name)


def command_render(args: argparse.Namespace) -> int:
    input_dir, work, output = Path(args.input).resolve(), Path(args.work).resolve(), Path(args.output).resolve()
    case: dict[str, Any] = {}
    try:
        case, _, manifest = prepare_inputs(input_dir, work, output)
        spec_path = Path(args.spec).resolve()
        raw_spec = load_json(spec_path)
        spec = normalize_spec(raw_spec)
        validate_sources(spec, manifest)
        svg_text, _ = render_svg(spec)
        version, _ = next_version(output)
        # Capture the previous mechanism before overwriting the latest editable draft.
        entry = change_entry(output, spec, version, args.change_summary)
        export_svg(svg_text, output / "pathway.svg", output / "pathway.png", output / "pathway.pdf")
        dump_json(output / "mechanism.json", spec)
        dump_json(output / "evidence_map.json", evidence_map(spec, manifest))
        checks = audit_exports(output / "pathway.svg", output / "pathway.png", output / "pathway.pdf", spec)
        dump_json(output / "export_checks.json", checks)
        history = {"versions": []}
        if (output / "changes.json").is_file():
            try:
                loaded = load_json(output / "changes.json")
                if isinstance(loaded.get("versions"), list):
                    history = loaded
            except Exception:
                pass
        history["versions"].append(entry)
        dump_json(output / "changes.json", history)
        archive_version(output, version)
        contract_assessment = assess_contract(case["output_contract"], output, spec.get("contract_confirmations", []))
        uncertainties = [
            {"relation_id": r["id"], "note": r["uncertainty_note"] or "Direction or interpretation is marked uncertain", "conflict_note": r["conflict_note"]}
            for r in spec["relations"] if r["uncertain"] or r["conflict_note"]
        ]
        limitations = list(spec["limitations"]) + checks["manual_checks"]
        if spec["synthetic"]:
            limitations.insert(0, "Synthetic A/B/C test data: no published biological claim, score, or real-world performance gain is asserted.")
        result = base_result(case, "success" if checks["status"] == "passed" else "failed")
        result.update({
            "stage": "rendered",
            "main_results": ["pathway.svg", "pathway.png", "pathway.pdf"],
            "files": file_records(output, MAIN_FILES),
            "sources": manifest["sources"],
            "evidence": spec["evidence"],
            "limitations": limitations,
            "uncertainties": uncertainties,
            "version": version,
            "changes": history["versions"],
            "output_contract_assessment": contract_assessment,
            "contract_status": "manual_review_required" if any(x["status"] == "review_required" for x in contract_assessment) else "checked",
            "export_checks": {"path": "export_checks.json", "status": checks["status"], "errors": checks["errors"]},
            "human_confirmation": checks["manual_checks"] + [f"Confirm output_contract {x['path']}" for x in contract_assessment if x["status"] == "review_required"],
        })
        dump_json(output / "result.json", result)
        print(json.dumps({"status": result["status"], "version": version, "output": str(output), "export_checks": checks["status"]}, ensure_ascii=False))
        return 0 if checks["status"] == "passed" else 1
    except SpecError as exc:
        write_failure(output, case, "needs_input" if exc.code in {"NO_SOURCE_MATERIAL", "UNKNOWN_SOURCE", "MISSING_EVIDENCE"} else "failed", exc, "render_validation")
        print(f"render validation failed [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        write_failure(output, case, "failed", exc, "render_or_export")
        print(f"render failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


def command_audit(args: argparse.Namespace) -> int:
    output = Path(args.output).resolve()
    case: dict[str, Any] = {}
    try:
        if (output / "result.json").is_file():
            existing = load_json(output / "result.json")
            case = {"case_id": existing.get("case_id"), "output_contract": existing.get("output_contract")}
        spec = normalize_spec(load_json(output / "mechanism.json"))
        checks = audit_exports(output / "pathway.svg", output / "pathway.png", output / "pathway.pdf", spec)
        dump_json(output / "export_checks.json", checks)
        print(json.dumps({"status": checks["status"], "errors": checks["errors"]}, ensure_ascii=False))
        return 0 if checks["status"] == "passed" else 1
    except Exception as exc:
        write_failure(output, case, "failed", exc, "audit")
        print(f"audit failed: {exc}", file=sys.stderr)
        return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("prepare", "render"):
        sub = subparsers.add_parser(command)
        sub.add_argument("--input", default="/input")
        sub.add_argument("--work", default="/app/work")
        sub.add_argument("--output", default="/app/output")
        if command == "render":
            sub.add_argument("--spec", required=True, help="Explicit human-reviewed mechanism JSON; no inference from filenames")
            sub.add_argument("--change-summary", default="Evidence-bound rendering; no declared semantic change")
    audit = subparsers.add_parser("audit")
    audit.add_argument("--output", default="/app/output")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "prepare":
        return command_prepare(args)
    if args.command == "render":
        return command_render(args)
    return command_audit(args)


if __name__ == "__main__":
    raise SystemExit(main())
