#!/usr/bin/env python3
"""Deterministic validation, SVG layout, export, and audit for evidence-bound pathways."""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ENTITY_TYPES = {"gene", "protein", "family", "complex", "small_molecule", "other"}
RELATION_TYPES = {"activation", "inhibition", "binding", "modification", "transport"}
SOURCE_TYPES = {"primary", "secondary", "synthetic", "user_provided"}
RELATION_STYLE = {
    "activation": {"color": "#1976D2", "dash": None, "label": "Activation", "marker": "arrow-blue"},
    "inhibition": {"color": "#C62828", "dash": None, "label": "Inhibition", "marker": "bar-red"},
    "binding": {"color": "#6A3FA0", "dash": None, "label": "Binding (undirected)", "marker": "circle-purple"},
    "modification": {"color": "#B26A00", "dash": "12 7", "label": "Modification", "marker": "arrow-open-orange"},
    "transport": {"color": "#14805E", "dash": "3 7", "label": "Transport", "marker": "arrow-green"},
}
ENTITY_STYLE = {
    "gene": {"label": "Gene", "fill": "#E8F1FB", "stroke": "#346A9A"},
    "protein": {"label": "Protein", "fill": "#EDF7ED", "stroke": "#39733D"},
    "family": {"label": "Family", "fill": "#FFF4DB", "stroke": "#8C6516"},
    "complex": {"label": "Complex", "fill": "#F1EAFA", "stroke": "#6A3FA0"},
    "small_molecule": {"label": "Small molecule", "fill": "#FCECEF", "stroke": "#9D4155"},
    "other": {"label": "Other / unspecified", "fill": "#F2F4F5", "stroke": "#59636B"},
}
NODE_W = 230
NODE_H = 94
CANVAS_W = 1400


class SpecError(ValueError):
    """A user-correctable mechanism specification error."""

    def __init__(self, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SpecError("MISSING_FILE", f"Required file not found: {path}") from exc
    except UnicodeDecodeError as exc:
        raise SpecError("NOT_UTF8", f"File is not valid UTF-8: {path}") from exc
    except json.JSONDecodeError as exc:
        raise SpecError("INVALID_JSON", f"Invalid JSON in {path}: {exc}") from exc


def dump_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SpecError("MISSING_FIELD", f"{field} must be a non-empty string")
    return value.strip()


def normalize_spec(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SpecError("INVALID_SPEC", "Mechanism specification must be a JSON object")
    title = _require_text(raw.get("title"), "title")
    entities_raw = raw.get("entities")
    relations_raw = raw.get("relations")
    evidence_raw = raw.get("evidence")
    if not isinstance(entities_raw, list) or not entities_raw:
        raise SpecError("MISSING_FIELD", "entities must be a non-empty array")
    if not isinstance(relations_raw, list) or not relations_raw:
        raise SpecError("MISSING_FIELD", "relations must be a non-empty array")
    if not isinstance(evidence_raw, list) or not evidence_raw:
        raise SpecError("MISSING_FIELD", "evidence must be a non-empty array")

    compartments: list[dict[str, str]] = []
    compartment_ids: set[str] = set()
    for index, item in enumerate(raw.get("compartments", [])):
        if not isinstance(item, dict):
            raise SpecError("INVALID_SPEC", f"compartments[{index}] must be an object")
        cid = _require_text(item.get("id"), f"compartments[{index}].id")
        if cid in compartment_ids:
            raise SpecError("DUPLICATE_ID", f"Duplicate compartment id: {cid}")
        compartment_ids.add(cid)
        compartments.append({"id": cid, "label": _require_text(item.get("label"), f"compartments[{index}].label")})

    entities: list[dict[str, Any]] = []
    entity_ids: set[str] = set()
    for index, item in enumerate(entities_raw):
        if not isinstance(item, dict):
            raise SpecError("INVALID_SPEC", f"entities[{index}] must be an object")
        prefix = f"entities[{index}]"
        eid = _require_text(item.get("id"), prefix + ".id")
        if eid in entity_ids:
            raise SpecError("DUPLICATE_ID", f"Duplicate entity id: {eid}")
        entity_ids.add(eid)
        etype = _require_text(item.get("type"), prefix + ".type")
        if etype not in ENTITY_TYPES:
            raise SpecError("INVALID_ENTITY_TYPE", f"Unsupported entity type {etype!r} for {eid}")
        compartment = str(item.get("compartment", "") or "").strip()
        if compartment and compartment not in compartment_ids:
            raise SpecError("UNKNOWN_COMPARTMENT", f"Entity {eid} references unknown compartment {compartment}")
        synonyms = item.get("synonyms", [])
        if not isinstance(synonyms, list) or any(not isinstance(x, str) for x in synonyms):
            raise SpecError("INVALID_SPEC", f"{prefix}.synonyms must be an array of strings")
        entities.append({
            "id": eid,
            "name": _require_text(item.get("name"), prefix + ".name"),
            "type": etype,
            "species": str(item.get("species", "") or "").strip(),
            "compartment": compartment,
            "synonyms": [x.strip() for x in synonyms if x.strip()],
            "display_label": str(item.get("display_label", "") or "").strip(),
        })

    # Names are normalized only for collision detection; original spelling is never replaced.
    name_groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    visible_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for entity in entities:
        normalized_name = re.sub(r"\s+", " ", entity["name"]).casefold()
        name_groups[(normalized_name, entity["type"], entity["species"].casefold(), entity["compartment"])].append(entity)
        visible = entity["display_label"] or entity["name"]
        visible_groups[(re.sub(r"\s+", " ", visible).casefold(), entity["compartment"])].append(entity)
    collisions = []
    for group in name_groups.values():
        if len(group) > 1:
            labels = [e["display_label"] or e["name"] for e in group]
            if len(set(labels)) == 1:
                collisions.append({"ids": [e["id"] for e in group], "name": group[0]["name"]})
    for group in visible_groups.values():
        if len(group) > 1:
            item = {"ids": [e["id"] for e in group], "name": group[0]["name"]}
            if item not in collisions:
                collisions.append(item)
    if collisions:
        raise SpecError(
            "AMBIGUOUS_ENTITY_NAME",
            "Same-name entities would be visually ambiguous; correct IDs or provide unique display_label values while retaining original name fields",
            collisions,
        )

    evidence: list[dict[str, Any]] = []
    evidence_ids: set[str] = set()
    for index, item in enumerate(evidence_raw):
        if not isinstance(item, dict):
            raise SpecError("INVALID_SPEC", f"evidence[{index}] must be an object")
        prefix = f"evidence[{index}]"
        evid = _require_text(item.get("id"), prefix + ".id")
        if evid in evidence_ids:
            raise SpecError("DUPLICATE_ID", f"Duplicate evidence id: {evid}")
        evidence_ids.add(evid)
        source_type = str(item.get("source_type", "user_provided"))
        if source_type not in SOURCE_TYPES:
            raise SpecError("INVALID_SOURCE_TYPE", f"Unsupported source_type {source_type!r} for {evid}")
        evidence.append({
            "id": evid,
            "source_id": _require_text(item.get("source_id"), prefix + ".source_id"),
            "locator": _require_text(item.get("locator"), prefix + ".locator"),
            "quote": _require_text(item.get("quote"), prefix + ".quote"),
            "source_type": source_type,
            "bibliographic": str(item.get("bibliographic", "") or ""),
            "doi": str(item.get("doi", "") or ""),
            "url": str(item.get("url", "") or ""),
            "notes": str(item.get("notes", "") or ""),
        })

    relations: list[dict[str, Any]] = []
    relation_ids: set[str] = set()
    for index, item in enumerate(relations_raw):
        if not isinstance(item, dict):
            raise SpecError("INVALID_SPEC", f"relations[{index}] must be an object")
        prefix = f"relations[{index}]"
        rid = _require_text(item.get("id"), prefix + ".id")
        if rid in relation_ids:
            raise SpecError("DUPLICATE_ID", f"Duplicate relation id: {rid}")
        relation_ids.add(rid)
        rtype = _require_text(item.get("type"), prefix + ".type")
        if rtype not in RELATION_TYPES:
            raise SpecError("INVALID_RELATION_TYPE", f"Unsupported relation type {rtype!r} for {rid}")
        source = _require_text(item.get("source"), prefix + ".source")
        target = _require_text(item.get("target"), prefix + ".target")
        if source not in entity_ids or target not in entity_ids:
            raise SpecError("UNKNOWN_ENTITY", f"Relation {rid} references unknown entity: {source} -> {target}")
        if source == target and not bool(item.get("feedback", False)):
            raise SpecError("SELF_LOOP", f"Self-loop {rid} must be explicitly marked as feedback")
        evidence_list = item.get("evidence_ids", [item.get("evidence_id")])
        if not isinstance(evidence_list, list) or not evidence_list:
            raise SpecError("MISSING_EVIDENCE", f"Relation {rid} needs at least one evidence id")
        evidence_list = [_require_text(x, prefix + ".evidence_ids") for x in evidence_list]
        missing_evidence = [x for x in evidence_list if x not in evidence_ids]
        if missing_evidence:
            raise SpecError("UNKNOWN_EVIDENCE", f"Relation {rid} references unknown evidence", missing_evidence)
        directed = item.get("directed", rtype != "binding")
        if not isinstance(directed, bool):
            raise SpecError("INVALID_SPEC", f"{prefix}.directed must be boolean")
        uncertain = item.get("uncertain", False)
        if not isinstance(uncertain, bool):
            raise SpecError("INVALID_SPEC", f"{prefix}.uncertain must be boolean")
        relations.append({
            "id": rid,
            "type": rtype,
            "source": source,
            "target": target,
            "evidence_ids": evidence_list,
            "directed": directed,
            "uncertain": uncertain,
            "uncertainty_note": str(item.get("uncertainty_note", "") or ""),
            "modification": str(item.get("modification", "") or ""),
            "feedback": bool(item.get("feedback", False)),
            "conflict_note": str(item.get("conflict_note", "") or ""),
            "qualifier": str(item.get("qualifier", "") or ""),
            "conditions": str(item.get("conditions", "") or ""),
        })

    if not compartments:
        compartments = [{"id": "unlocalized", "label": "Compartment not stated"}]
    for entity in entities:
        if not entity["compartment"]:
            entity["compartment"] = compartments[0]["id"] if len(compartments) == 1 else "unlocalized"
    if any(e["compartment"] == "unlocalized" for e in entities) and "unlocalized" not in compartment_ids:
        if not any(c["id"] == "unlocalized" for c in compartments):
            compartments.append({"id": "unlocalized", "label": "Compartment not stated"})
    compartment_ids = {c["id"] for c in compartments}
    missing_compartment = [e["id"] for e in entities if e["compartment"] not in compartment_ids]
    if missing_compartment:
        raise SpecError("UNKNOWN_COMPARTMENT", "Entities lack a resolvable compartment", missing_compartment)

    synthetic = raw.get("synthetic", False)
    if not isinstance(synthetic, bool):
        raise SpecError("INVALID_SPEC", "synthetic must be boolean")
    if synthetic and any(e["source_type"] != "synthetic" for e in evidence):
        raise SpecError("SYNTHETIC_LABEL", "All evidence in a synthetic test must use source_type=synthetic")
    if not synthetic and any(e["source_type"] == "synthetic" for e in evidence):
        raise SpecError("SYNTHETIC_LABEL", "Synthetic evidence cannot be presented as published or user evidence")

    return {
        "schema_version": SCHEMA_VERSION,
        "title": title,
        "synthetic": synthetic,
        "compartments": compartments,
        "entities": entities,
        "relations": relations,
        "evidence": evidence,
        "limitations": [str(x) for x in raw.get("limitations", [])],
        "notes": [str(x) for x in raw.get("notes", [])],
        "changes": raw.get("changes", []) if isinstance(raw.get("changes", []), list) else [],
        "contract_confirmations": raw.get("contract_confirmations", []) if isinstance(raw.get("contract_confirmations", []), list) else [],
    }


def validate_sources(spec: dict[str, Any], manifest: dict[str, Any]) -> None:
    known = {s["source_id"] for s in manifest.get("sources", [])}
    if not known:
        raise SpecError("NO_SOURCE_MATERIAL", "No source material is available; refusing to render an unsupported pathway")
    missing = sorted({e["source_id"] for e in spec["evidence"] if e["source_id"] not in known})
    if missing:
        raise SpecError("UNKNOWN_SOURCE", "Evidence references source IDs absent from the material manifest", missing)


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1 for ch in text)


def wrap_text(text: str, max_width: int, max_lines: int = 3) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    tokens = words if len(words) > 1 else list(text)
    separator = " " if len(words) > 1 else ""
    for token in tokens:
        candidate = current + (separator if current else "") + token
        if current and _display_width(candidate) > max_width:
            lines.append(current)
            current = token
        else:
            current = candidate
        if len(lines) == max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    consumed = separator.join(lines) if separator else "".join(lines)
    if _display_width(consumed) < _display_width(text) and lines:
        while lines[-1] and _display_width(lines[-1] + "…") > max_width:
            lines[-1] = lines[-1][:-1]
        lines[-1] += "…"
    return lines or [""]


def layout(spec: dict[str, Any]) -> dict[str, Any]:
    by_compartment: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entity in spec["entities"]:
        by_compartment[entity["compartment"]].append(entity)
    nodes: dict[str, dict[str, Any]] = {}
    compartment_boxes: dict[str, dict[str, Any]] = {}
    y = 105.0
    for compartment in spec["compartments"]:
        members = by_compartment.get(compartment["id"], [])
        if not members:
            continue
        columns = min(4, max(1, len(members)))
        rows = math.ceil(len(members) / columns)
        height = 60 + rows * 126 + 24
        compartment_boxes[compartment["id"]] = {"x": 55, "y": y, "width": 1290, "height": height, "label": compartment["label"]}
        usable_width = 1210
        for index, entity in enumerate(members):
            row, column = divmod(index, columns)
            x = 95 + (usable_width / columns) * column + (usable_width / columns - NODE_W) / 2
            ny = y + 58 + row * 126
            nodes[entity["id"]] = {"x": x, "y": ny, "width": NODE_W, "height": NODE_H, "cx": x + NODE_W / 2, "cy": ny + NODE_H / 2, "entity": entity}
        y += height + 26
    legend_y = y + 8
    note_count = sum(len(wrap_text(note, 150, 2)) for note in spec["notes"] + spec["limitations"])
    height = max(760, int(legend_y + 250 + max(1, note_count) * 20 + 50))
    return {"width": CANVAS_W, "height": height, "nodes": nodes, "compartments": compartment_boxes, "legend_y": legend_y}


def _border_point(node: dict[str, Any], toward_x: float, toward_y: float) -> tuple[float, float]:
    dx, dy = toward_x - node["cx"], toward_y - node["cy"]
    if abs(dx) < 1e-8 and abs(dy) < 1e-8:
        return node["cx"], node["cy"]
    scale = 1 / max(abs(dx) / (node["width"] / 2), abs(dy) / (node["height"] / 2))
    return node["cx"] + dx * scale, node["cy"] + dy * scale


def relation_geometry(relation: dict[str, Any], nodes: dict[str, Any], curve: float = 0.0) -> dict[str, Any]:
    source, target = nodes[relation["source"]], nodes[relation["target"]]
    if source["entity"]["id"] == target["entity"]["id"]:
        sx, sy = source["x"] + source["width"] * 0.7, source["y"]
        tx, ty = source["x"] + source["width"] * 0.3, source["y"]
        cx, cy = source["cx"], source["y"] - 100
    else:
        sx, sy = _border_point(source, target["cx"], target["cy"])
        tx, ty = _border_point(target, source["cx"], source["cy"])
        mx, my = (sx + tx) / 2, (sy + ty) / 2
        dx, dy = tx - sx, ty - sy
        length = max(1.0, math.hypot(dx, dy))
        cx, cy = mx - dy / length * curve, my + dx / length * curve
    d = f"M {sx:.2f} {sy:.2f} Q {cx:.2f} {cy:.2f} {tx:.2f} {ty:.2f}"
    return {"d": d, "start": [sx, sy], "end": [tx, ty], "control": [cx, cy], "mid": [(sx + 2 * cx + tx) / 4, (sy + 2 * cy + ty) / 4]}


def _curves(spec: dict[str, Any]) -> dict[str, float]:
    pair_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for relation in spec["relations"]:
        pair_groups[tuple(sorted((relation["source"], relation["target"])))].append(relation)
    curves: dict[str, float] = {}
    for group in pair_groups.values():
        reciprocal = len({(r["source"], r["target"]) for r in group}) > 1
        for index, relation in enumerate(group):
            if relation["feedback"]:
                curves[relation["id"]] = 100 + 35 * index
            elif reciprocal:
                # Keep the same signed curvature when source/target reverses:
                # the reversed tangent then places the two paths on opposite sides.
                curves[relation["id"]] = 55 + 20 * index
            elif len(group) > 1:
                curves[relation["id"]] = (index - (len(group) - 1) / 2) * 45
            else:
                curves[relation["id"]] = 0
    return curves


def _attrs(**values: Any) -> str:
    parts = []
    for key, value in values.items():
        if value is None:
            continue
        key = key.rstrip("_").replace("_", "-")
        parts.append(f'{key}="{html.escape(str(value), quote=True)}"')
    return " ".join(parts)


def _tag(name: str, content: str = "", **attrs: Any) -> str:
    attributes = _attrs(**attrs)
    return f"<{name}{' ' if attributes else ''}{attributes}>{content}</{name}>"


def _marker_definitions() -> str:
    markers = []
    for marker_id, color, path, fill in [
        ("arrow-blue", "#1976D2", "M 0 0 L 12 6 L 0 12 z", "#1976D2"),
        ("arrow-green", "#14805E", "M 0 0 L 12 6 L 0 12 z", "#14805E"),
        ("arrow-open-orange", "#B26A00", "M 0 0 L 12 6 L 0 12 z", "#FFFFFF"),
        ("bar-red", "#C62828", "M 9 0 L 9 12", "none"),
        ("circle-purple", "#6A3FA0", "M 6 2 A 4 4 0 1 0 6 10 A 4 4 0 1 0 6 2", "#6A3FA0"),
    ]:
        stroke = "none" if marker_id.startswith("circle") else color
        content = _tag("path", d=path, fill=fill, stroke=stroke, stroke_width=2.2, stroke_linecap="round")
        markers.append(_tag("marker", content, id=marker_id, markerWidth=14, markerHeight=14, refX=11, refY=6, viewBox="0 0 12 12", orient="auto", markerUnits="userSpaceOnUse"))
    return "".join(markers)


def _node_svg(node: dict[str, Any]) -> str:
    entity = node["entity"]
    x, y, w, h = node["x"], node["y"], node["width"], node["height"]
    style = ENTITY_STYLE[entity["type"]]
    common = {"fill": style["fill"], "stroke": style["stroke"], "stroke_width": 2}
    if entity["type"] == "gene":
        shape = _tag("rect", x=x, y=y, width=w, height=h, rx=20, **common)
    elif entity["type"] == "complex":
        points = f"{x+22},{y} {x+w-22},{y} {x+w},{y+h/2} {x+w-22},{y+h} {x+22},{y+h} {x},{y+h/2}"
        shape = _tag("polygon", points=points, **common)
    elif entity["type"] == "small_molecule":
        shape = _tag("ellipse", cx=node["cx"], cy=node["cy"], rx=w/2, ry=h/2, **common)
    else:
        shape = _tag("rect", x=x, y=y, width=w, height=h, rx=5, **common)
        if entity["type"] == "family":
            shape += _tag("rect", x=x+6, y=y+6, width=w-12, height=h-12, rx=3, fill="none", stroke=style["stroke"], stroke_width=1.2)
        elif entity["type"] == "other":
            shape = _tag("rect", x=x, y=y, width=w, height=h, rx=5, stroke_dasharray="6 4", **common)
    label = entity["display_label"] or entity["name"]
    lines = wrap_text(label, 29, 3)
    tspans = "".join(_tag("tspan", html.escape(line), x=node["cx"], dy=18 if i else 0) for i, line in enumerate(lines))
    name_y = node["cy"] - (len(lines) - 1) * 9 - 5
    text = _tag("text", tspans, x=node["cx"], y=name_y, text_anchor="middle", font_size=16, font_weight=600, fill="#17232D")
    meta = entity["type"].replace("_", " ") + " | " + (entity["species"] or "species not stated")
    meta_y = y + h - (22 if entity["type"] == "small_molecule" else 9)
    meta_text = _tag("text", html.escape(meta), x=node["cx"], y=meta_y, text_anchor="middle", font_size=11, fill="#44515B")
    description = html.escape(json.dumps({"name": entity["name"], "synonyms": entity["synonyms"], "species": entity["species"], "type": entity["type"]}, ensure_ascii=False))
    return _tag("g", _tag("title", description) + shape + text + meta_text, id="node-" + entity["id"], class_="entity-node", data_entity_id=entity["id"], data_entity_type=entity["type"], data_species=entity["species"], data_compartment=entity["compartment"])


def _legend_svg(y: float) -> str:
    content = [_tag("text", "Legend / 图例", x=70, y=y+28, font_size=20, font_weight=700, fill="#17232D")]
    x_positions = [85, 500, 915]
    for index, (rtype, style) in enumerate(RELATION_STYLE.items()):
        row, col = divmod(index, 3)
        x, ly = x_positions[col], y + 62 + row * 44
        dash = style["dash"]
        marker_start = "url(#circle-purple)" if rtype == "binding" else None
        marker_end = f"url(#{style['marker']})" if rtype != "binding" else "url(#circle-purple)"
        line = _tag("line", x1=x, y1=ly, x2=x+90, y2=ly, stroke=style["color"], stroke_width=3, stroke_dasharray=dash, marker_start=marker_start, marker_end=marker_end)
        content.append(_tag("g", line + _tag("text", style["label"], x=x+112, y=ly+5, font_size=14, fill="#26343D"), id="legend-relation-" + rtype, data_relation_type=rtype))
    base_y = y + 154
    for index, (etype, style) in enumerate(ENTITY_STYLE.items()):
        x = 85 + index * 205
        common = {"fill": style["fill"], "stroke": style["stroke"], "stroke_width": 1.5}
        if etype == "complex":
            points = f"{x+6},{base_y} {x+24},{base_y} {x+30},{base_y+11} {x+24},{base_y+22} {x+6},{base_y+22} {x},{base_y+11}"
            shape = _tag("polygon", points=points, **common)
        elif etype == "small_molecule":
            shape = _tag("ellipse", cx=x+15, cy=base_y+11, rx=15, ry=11, **common)
        else:
            shape = _tag("rect", x=x, y=base_y, width=30, height=22, rx=8 if etype == "gene" else 3, stroke_dasharray="4 3" if etype == "other" else None, **common)
            if etype == "family":
                shape += _tag("rect", x=x+3, y=base_y+3, width=24, height=16, rx=2, fill="none", stroke=style["stroke"], stroke_width=0.8)
        content.append(shape + _tag("text", style["label"], x=x+38, y=base_y+16, font_size=13, fill="#26343D"))
    content.append(_tag("polygon", points="1240,"+str(y+26)+" 1250,"+str(y+36)+" 1240,"+str(y+46)+" 1230,"+str(y+36), fill="#FFF2CC", stroke="#9A6A00") + _tag("text", "? uncertain", x=1260, y=y+41, font_size=13, fill="#6B4A00"))
    return _tag("g", "".join(content), id="layer-legend", **{"inkscape:groupmode": "layer"}, **{"inkscape:label": "Legend"})


def render_svg(spec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    model = layout(spec)
    width, height = model["width"], model["height"]
    title = html.escape(spec["title"])
    subtitle = "SYNTHETIC TEST — NOT PUBLISHED EVIDENCE" if spec["synthetic"] else "Evidence-bound graphical representation; see evidence_map.json"
    # Cairo uses one face at a time; select a CJK-capable native face rather than
    # relying on Arial fallback, which can produce tofu boxes in real exports.
    font_family = "Microsoft YaHei" if sys.platform.startswith("win") else ("PingFang SC" if sys.platform == "darwin" else "Noto Sans CJK SC")
    parts = [f'<svg xmlns="{SVG_NS}" xmlns:xlink="{XLINK_NS}" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="svg-title svg-desc" font-family="{font_family}">']
    parts.append(_tag("title", title, id="svg-title"))
    parts.append(_tag("desc", html.escape(subtitle + ". Stable IDs connect all objects to mechanism.json."), id="svg-desc"))
    parts.append(_tag("defs", _marker_definitions()))
    parts.append(_tag("rect", x=0, y=0, width=width, height=height, fill="#FFFFFF"))
    title_content = _tag("text", title, x=55, y=48, font_size=28, font_weight=700, fill="#14232E") + _tag("text", html.escape(subtitle), x=55, y=76, font_size=14, fill="#52616B")
    parts.append(_tag("g", title_content, id="layer-title", **{"inkscape:groupmode": "layer"}, **{"inkscape:label": "Title"}))
    compartment_content = []
    for cid, box in model["compartments"].items():
        compartment_content.append(_tag("g", _tag("rect", x=box["x"], y=box["y"], width=box["width"], height=box["height"], rx=16, fill="#F8FAFB", stroke="#AAB6BE", stroke_width=1.5) + _tag("text", html.escape(box["label"]), x=box["x"]+18, y=box["y"]+31, font_size=18, font_weight=700, fill="#43515B"), id="compartment-" + cid, data_compartment_id=cid))
    parts.append(_tag("g", "".join(compartment_content), id="layer-compartments", **{"inkscape:groupmode": "layer"}, **{"inkscape:label": "Compartments"}))
    curves = _curves(spec)
    edges = []
    for relation in spec["relations"]:
        style = RELATION_STYLE[relation["type"]]
        geometry = relation_geometry(relation, model["nodes"], curves[relation["id"]])
        marker_start = "url(#circle-purple)" if relation["type"] == "binding" else None
        marker_end = f"url(#{style['marker']})" if relation["directed"] or relation["type"] == "binding" else None
        path = _tag("path", d=geometry["d"], fill="none", stroke=style["color"], stroke_width=3, stroke_dasharray=style["dash"], stroke_linecap="round", marker_start=marker_start, marker_end=marker_end, class_="relation-stroke")
        mx, my = geometry["mid"]
        annotations = []
        if relation["type"] == "modification" and relation["modification"]:
            modification_label = wrap_text(relation["modification"], 42, 1)[0]
            label_width = min(300, max(60, _display_width(modification_label) * 7 + 12))
            annotations.append(_tag("rect", x=mx+2, y=my-26, width=label_width, height=22, rx=4, fill="#FFFFFF", fill_opacity=0.92))
            annotations.append(_tag("text", html.escape(modification_label), x=mx+8, y=my-9, font_size=13, fill=style["color"]))
        if relation["uncertain"]:
            diamond = f"{mx},{my-10} {mx+10},{my} {mx},{my+10} {mx-10},{my}"
            annotations.append(_tag("polygon", points=diamond, fill="#FFF2CC", stroke="#9A6A00", stroke_width=1.5))
            annotations.append(_tag("text", "?", x=mx, y=my+5, text_anchor="middle", font_size=14, font_weight=700, fill="#6B4A00"))
        title_data = html.escape(f"{relation['source']} -> {relation['target']}; evidence: {', '.join(relation['evidence_ids'])}")
        edges.append(_tag("g", _tag("title", title_data) + path + "".join(annotations), id="edge-" + relation["id"], class_="relation-edge", data_relation_id=relation["id"], data_relation_type=relation["type"], data_source=relation["source"], data_target=relation["target"], data_directed=str(relation["directed"]).lower(), data_evidence=" ".join(relation["evidence_ids"])))
    parts.append(_tag("g", "".join(edges), id="layer-relations", **{"inkscape:groupmode": "layer"}, **{"inkscape:label": "Relations"}))
    parts.append(_tag("g", "".join(_node_svg(model["nodes"][e["id"]]) for e in spec["entities"]), id="layer-nodes", **{"inkscape:groupmode": "layer"}, **{"inkscape:label": "Entities"}))
    parts.append(_legend_svg(model["legend_y"]))
    note_lines = spec["notes"] + spec["limitations"]
    note_content = [_tag("text", "Notes and limitations", x=65, y=model["legend_y"]+224, font_size=14, font_weight=700, fill="#4A5963")]
    ny = model["legend_y"] + 246
    for note in note_lines or ["No additional note recorded; inspect evidence_map.json and export_checks.json."]:
        for line in wrap_text(note, 150, 2):
            note_content.append(_tag("text", html.escape(line), x=65, y=ny, font_size=12, fill="#53616A"))
            ny += 18
    parts.append(_tag("g", "".join(note_content), id="layer-notes", **{"inkscape:groupmode": "layer"}, **{"inkscape:label": "Notes"}))
    parts.append("</svg>")
    return "\n".join(parts), model


def export_svg(svg_text: str, svg_path: Path, png_path: Path, pdf_path: Path, scale: float = 2.0) -> None:
    try:
        import cairosvg
    except ImportError as exc:
        raise RuntimeError("CairoSVG is required for real PNG and PDF export; install requirements.txt") from exc
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(svg_text, encoding="utf-8")
    cairosvg.svg2png(bytestring=svg_text.encode("utf-8"), write_to=str(png_path), scale=scale)
    cairosvg.svg2pdf(bytestring=svg_text.encode("utf-8"), write_to=str(pdf_path))


def _node_overlaps(model: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = list(model["nodes"].values())
    overlaps = []
    for index, a in enumerate(nodes):
        for b in nodes[index+1:]:
            ix = max(0, min(a["x"]+a["width"], b["x"]+b["width"]) - max(a["x"], b["x"]))
            iy = max(0, min(a["y"]+a["height"], b["y"]+b["height"]) - max(a["y"], b["y"]))
            if ix > 0 and iy > 0:
                overlaps.append({"a": a["entity"]["id"], "b": b["entity"]["id"], "area": ix*iy})
    return overlaps


def _reciprocal_edge_collisions(spec: dict[str, Any], model: dict[str, Any]) -> list[dict[str, Any]]:
    curves = _curves(spec)
    geometry = {r["id"]: relation_geometry(r, model["nodes"], curves[r["id"]]) for r in spec["relations"]}
    collisions = []
    relations = spec["relations"]
    for index, first in enumerate(relations):
        for second in relations[index+1:]:
            same_pair = {first["source"], first["target"]} == {second["source"], second["target"]}
            if not same_pair:
                continue
            a, b = geometry[first["id"]]["mid"], geometry[second["id"]]["mid"]
            distance = math.hypot(a[0]-b[0], a[1]-b[1])
            if distance < 20:
                collisions.append({"a": first["id"], "b": second["id"], "midpoint_distance": round(distance, 2)})
    return collisions


def audit_svg(svg_path: Path, spec: dict[str, Any]) -> dict[str, Any]:
    try:
        root = ET.parse(svg_path).getroot()
    except (ET.ParseError, FileNotFoundError) as exc:
        return {"passed": False, "errors": [f"SVG cannot be parsed: {exc}"], "relations": []}
    ns = {"s": SVG_NS}
    layers = {element.get("id") for element in root.findall(".//s:g", ns)}
    required_layers = {"layer-title", "layer-compartments", "layer-relations", "layer-nodes", "layer-legend", "layer-notes"}
    errors = [f"Missing SVG layer: {x}" for x in sorted(required_layers-layers)]
    model = layout(spec)
    curves = _curves(spec)
    relation_results = []
    for relation in spec["relations"]:
        group = root.find(f".//s:g[@id='edge-{relation['id']}']", ns)
        expected_geometry = relation_geometry(relation, model["nodes"], curves[relation["id"]])["d"]
        item = {"relation_id": relation["id"], "expected_source": relation["source"], "expected_target": relation["target"], "passed": False}
        if group is None:
            item["error"] = "Missing edge group"
            errors.append(f"Missing edge: {relation['id']}")
            relation_results.append(item)
            continue
        path = group.find("s:path", ns)
        expected_marker = f"url(#{RELATION_STYLE[relation['type']]['marker']})" if relation["directed"] or relation["type"] == "binding" else None
        actual = {
            "source": group.get("data-source"), "target": group.get("data-target"),
            "type": group.get("data-relation-type"), "directed": group.get("data-directed"),
            "geometry": path.get("d") if path is not None else None,
            "marker_end": path.get("marker-end") if path is not None else None,
        }
        item["actual"] = actual
        item["passed"] = (
            actual["source"] == relation["source"] and actual["target"] == relation["target"]
            and actual["type"] == relation["type"] and actual["directed"] == str(relation["directed"]).lower()
            and actual["geometry"] == expected_geometry and actual["marker_end"] == expected_marker
        )
        if not item["passed"]:
            errors.append(f"Edge orientation, type, geometry, or endpoint mismatch: {relation['id']}")
        relation_results.append(item)
    entity_groups = root.findall(".//s:g[@class='entity-node']", ns)
    actual_entity_ids = {g.get("data-entity-id") for g in entity_groups}
    expected_entity_ids = {e["id"] for e in spec["entities"]}
    if actual_entity_ids != expected_entity_ids:
        errors.append("Entity IDs differ between mechanism.json and SVG")
    reciprocal_collisions = _reciprocal_edge_collisions(spec, model)
    if reciprocal_collisions:
        errors.append("Reciprocal or parallel relation paths overlap at their midpoints")
    return {
        "passed": not errors,
        "errors": errors,
        "layers": sorted(layers),
        "selectable_text_elements": len(root.findall(".//s:text", ns)),
        "entity_ids": sorted(actual_entity_ids),
        "relations": relation_results,
        "node_overlaps": _node_overlaps(model),
        "reciprocal_edge_collisions": reciprocal_collisions,
    }


def audit_exports(svg_path: Path, png_path: Path, pdf_path: Path, spec: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"status": "passed", "svg": audit_svg(svg_path, spec), "files": {}, "manual_checks": []}
    errors: list[str] = []
    for path in (svg_path, png_path, pdf_path):
        if not path.is_file() or path.stat().st_size == 0:
            errors.append(f"Missing or empty export: {path.name}")
            continue
        result["files"][path.name] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
    if png_path.is_file():
        data = png_path.read_bytes()
        valid_header = data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) > 33
        result["png"] = {"signature_valid": valid_header}
        if valid_header:
            result["png"].update({"width": int.from_bytes(data[16:20], "big"), "height": int.from_bytes(data[20:24], "big")})
        else:
            errors.append("PNG signature is invalid")
    if pdf_path.is_file():
        result["pdf"] = {"header_valid": pdf_path.read_bytes().startswith(b"%PDF-")}
        if not result["pdf"]["header_valid"]:
            errors.append("PDF header is invalid")
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        if png_path.is_file():
            pix = fitz.Pixmap(str(png_path))
            samples = pix.samples
            result["png"]["nonblank_pixels"] = len(set(samples)) > 1 if pix.n <= 4 else None
            if result["png"]["nonblank_pixels"] is False:
                errors.append("PNG appears blank")
        if pdf_path.is_file():
            with fitz.open(str(pdf_path)) as document:
                result["pdf"].update({"pages": len(document), "page_sizes": [[round(p.rect.width, 2), round(p.rect.height, 2)] for p in document], "text_characters": sum(len(p.get_text()) for p in document), "fonts": sorted({f[3] for p in document for f in p.get_fonts()})})
                if len(document) != 1:
                    errors.append("PDF must contain exactly one pathway page")
                if result["pdf"]["text_characters"] == 0:
                    errors.append("PDF has no extractable text")
    except ImportError:
        result["manual_checks"].append("PyMuPDF unavailable: PDF page/text and PNG pixel checks not run")
    except Exception as exc:
        errors.append(f"Render reopening failed: {type(exc).__name__}: {exc}")
    if not result["svg"]["passed"]:
        errors.extend(result["svg"]["errors"])
    if result["svg"].get("node_overlaps"):
        errors.append("Node rectangles overlap")
    expected_width = layout(spec)["width"] * 2
    if result.get("png", {}).get("width") not in {None, expected_width}:
        errors.append("PNG width does not match the 2x SVG export")
    result["manual_checks"].extend([
        "Inspect the rasterized PDF at full and thumbnail size for font substitution, clipping, edge crossings, and legibility.",
        "Compare every relation and qualifier with the cited original material; deterministic orientation checks cannot establish biological truth.",
    ])
    result["errors"] = errors
    result["status"] = "passed" if not errors else "failed"
    return result


def evidence_map(spec: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    evidence_by_id = {e["id"]: e for e in spec["evidence"]}
    sources_by_id = {s["source_id"]: s for s in manifest.get("sources", [])}
    relations = []
    for relation in spec["relations"]:
        evidence_records = []
        for evid in relation["evidence_ids"]:
            evidence = evidence_by_id[evid]
            source = sources_by_id.get(evidence["source_id"], {})
            evidence_records.append({**evidence, "original_file": source.get("original_path"), "sha256": source.get("sha256")})
        relations.append({**relation, "evidence_records": evidence_records})
    return {
        "schema_version": SCHEMA_VERSION,
        "synthetic": spec["synthetic"],
        "entities": spec["entities"],
        "relations": relations,
        "unused_evidence_ids": sorted(set(evidence_by_id)-{eid for r in spec["relations"] for eid in r["evidence_ids"]}),
        "counts": {"entities": len(spec["entities"]), "relations": len(spec["relations"]), "evidence": len(spec["evidence"])},
    }
