"""Automatic .lyp / .lyt / .drc parser & klink StackSpec-compatible Tech Profile engine.

Design principles (zero hallucination):
- `.lyp` & `.lyt` are pure XML: parsed deterministically with Python stdlib ElementTree.
- `.drc` / `.lydrc` are Ruby DSL scripts: ONLY explicit `input(L, D)` bindings and explicit
  literal width/space/enclosing/separation/overlap/min_area rules are extracted. Dynamic
  Ruby loops/macros/conditionals are counted honestly as `dynamic_unparsed_count` and NEVER guessed.
- Outputs a canonical `TechStackProfile` directly compatible with `klink.process_stack.StackSpec`.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Optional
import xml.etree.ElementTree as ET

_SOURCE_LD_RE = re.compile(r"(\d{1,5})\s*/\s*(\d{1,5})")
_INPUT_VAR_RE = re.compile(
    r"^\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*input\s*\(\s*[\"']?(\d{1,5})(?:\s*[,/]\s*(\d{1,5}))?[\"']?\s*\)",
    re.M,
)
_CONST_NUM_RE = re.compile(
    r"^\s*([A-Z][A-Z0-9_]{1,32}|[a-z_][a-z0-9_]{1,32})\s*=\s*([0-9]+(?:\.[0-9]+)?)(?:\.um2?|\.nm)?\s*(?:#.*)?$",
    re.M,
)
_OUTPUT_RE = re.compile(r'\.output\s*\(\s*["\']([^"\']+)["\'](?:\s*,\s*["\']([^"\']*)["\'])?')
_DYNAMIC_HINT_RE = re.compile(r"^\s*(?:def\s+|for\s+|while\s+|\w+\.each\b)", re.M)

# Traditional & Universal DRC check patterns
_RULE_PATTERNS = (
    # var.width(0.14.um) or var.drc(width < 0.14)
    ("min_width", re.compile(r"\b([a-zA-Z_]\w*)\s*\.\s*(?:width\s*\(\s*([^,)]+)|drc\s*\(\s*width\s*<=?\s*([^,)]+))")),
    ("min_space", re.compile(r"\b([a-zA-Z_]\w*)\s*\.\s*(?:space\s*\(\s*([^,)]+)|drc\s*\(\s*space\s*<=?\s*([^,)]+))")),
    (
        "enclosure",
        re.compile(
            r"\b([a-zA-Z_]\w*)\s*\.\s*(?:enclosing\s*\(\s*([a-zA-Z_]\w*)\s*,\s*([^,)]+)"
            r"|drc\s*\(\s*enclosing\s*\(\s*([a-zA-Z_]\w*)\s*\)\s*<=?\s*([^,)]+))"
        ),
    ),
    (
        "separation",
        re.compile(
            r"\b([a-zA-Z_]\w*)\s*\.\s*(?:separation\s*\(\s*([a-zA-Z_]\w*)\s*,\s*([^,)]+)"
            r"|drc\s*\(\s*(?:sep|separation)\s*\(\s*([a-zA-Z_]\w*)\s*\)\s*<=?\s*([^,)]+))"
        ),
    ),
    (
        "overlap",
        re.compile(
            r"\b([a-zA-Z_]\w*)\s*\.\s*(?:overlap\s*\(\s*([a-zA-Z_]\w*)\s*,\s*([^,)]+)"
            r"|drc\s*\(\s*overlap\s*\(\s*([a-zA-Z_]\w*)\s*\)\s*<=?\s*([^,)]+))"
        ),
    ),
    (
        "min_area",
        re.compile(
            r"\b([a-zA-Z_]\w*)\s*\.\s*(?:min_area\s*\(\s*([^,)]+)"
            r"|with_area\s*\(\s*nil\s*,\s*([^,)]+)"
            r"|drc\s*\(\s*area\s*<=?\s*([^,)]+))"
        ),
    ),
)

_METAL_NAME_RE = re.compile(r"^(?:m|met|metal|al|cu|ti|au|topmetal|tm|sd|gate|ito|mo)[\s_\-]?(\d*)\b", re.I)
_VIA_NAME_RE = re.compile(r"^(?:v|via|cnt|cont|contact|ct|pv|padvia)[\s_\-]?(\d*)\b", re.I)


def _clean_source_ld(raw_source: str) -> str:
    """Normalize KLayout .lyp <source> like '11/0@1' or 'M1 11/0' -> '11/0'."""
    s = str(raw_source or "").strip()
    if not s or "*" in s:
        return ""
    s = s.split("@", 1)[0].strip()
    m = _SOURCE_LD_RE.search(s)
    if not m:
        return ""
    return "%d/%d" % (int(m.group(1)), int(m.group(2)))


def parse_lyp_xml(xml_text: str, *, source_file: str = "") -> dict[str, Any]:
    """Parse KLayout .lyp XML recursively (including nested <group-members>)."""
    text = (xml_text or "").strip()
    if not text:
        return {"ok": False, "error": "empty .lyp", "layers": {}, "name_to_ld": {}, "ordered": []}
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return {"ok": False, "error": ".lyp XML 解析失败: %s" % exc, "layers": {}, "name_to_ld": {}, "ordered": []}

    layers: dict[str, dict[str, Any]] = {}
    name_to_ld: dict[str, str] = {}
    ordered: list[dict[str, Any]] = []

    def walk(node: ET.Element, group_stack: list[str]) -> None:
        for prop in node.findall("properties"):
            raw_name = (prop.findtext("name") or "").strip()
            raw_src = (prop.findtext("source") or "").strip()
            frame_col = (prop.findtext("frame-color") or "").strip()
            fill_col = (prop.findtext("fill-color") or "").strip()
            vis_text = (prop.findtext("visible") or "true").strip().lower()
            visible = vis_text not in ("false", "0", "no")

            gm = prop.find("group-members")
            ld = _clean_source_ld(raw_src)
            if ld:
                clean_name = raw_name or ld
                rec = {
                    "ld": ld,
                    "name": clean_name,
                    "group": "/".join(group_stack),
                    "frame_color": frame_col,
                    "fill_color": fill_col,
                    "visible": visible,
                    "source_file": source_file,
                }
                layers[ld] = rec
                ordered.append(rec)
                if raw_name:
                    name_to_ld[raw_name.lower()] = ld
                    # Also index concise token before dash/space/parens e.g. "M1 - Metal 1" -> "m1"
                    short_tok = re.split(r"[\s\-—:(（]+", raw_name)[0].strip().lower()
                    if short_tok and len(short_tok) >= 2 and short_tok not in name_to_ld:
                        name_to_ld[short_tok] = ld

            if gm is not None:
                next_stack = group_stack + ([raw_name] if raw_name else [])
                walk(gm, next_stack)

    walk(root, [])
    return {
        "ok": True,
        "source_file": source_file,
        "layer_count": len(layers),
        "layers": layers,
        "name_to_ld": name_to_ld,
        "ordered": ordered,
    }


def parse_lyp_file(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": ".lyp 文件不存在: %s" % p, "layers": {}, "name_to_ld": {}, "ordered": []}
    return parse_lyp_xml(p.read_text(encoding="utf-8", errors="replace"), source_file=p.name)


def parse_lyt_xml(xml_text: str, *, source_file: str = "") -> dict[str, Any]:
    """Parse KLayout Technology (.lyt) XML for name, description, dbu, and linked .lyp file."""
    text = (xml_text or "").strip()
    if not text:
        return {"ok": False, "error": "empty .lyt"}
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return {"ok": False, "error": ".lyt XML 解析失败: %s" % exc}

    dbu: Optional[float] = None
    dbu_raw = (root.findtext("dbu") or "").strip()
    if dbu_raw:
        try:
            dbu = float(dbu_raw)
        except ValueError:
            dbu = None
    return {
        "ok": True,
        "source_file": source_file,
        "name": (root.findtext("name") or "").strip(),
        "description": (root.findtext("description") or "").strip(),
        "dbu": dbu,
        "layer_properties_file": (root.findtext("layer-properties-file") or "").strip(),
        "base_path": (root.findtext("base-path") or "").strip(),
    }


def parse_lyt_file(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": ".lyt 文件不存在: %s" % p}
    return parse_lyt_xml(p.read_text(encoding="utf-8", errors="replace"), source_file=p.name)


def _eval_literal_um(expr: str, constants: dict[str, float]) -> Optional[float]:
    s = (expr or "").strip().strip(")")
    if not s:
        return None
    scale = 1.0
    if s.endswith(".nm"):
        scale = 0.001
        s = s[:-3].strip()
    elif s.endswith(".um2"):
        s = s[:-4].strip()
    elif s.endswith(".um"):
        s = s[:-3].strip()
    if s in constants:
        return round(constants[s] * scale, 6)
    try:
        return round(float(s) * scale, 6)
    except ValueError:
        return None


def parse_drc_rules_conservative(drc_text: str, *, source_file: str = "") -> dict[str, Any]:
    """Conservatively extract explicit layer bindings and literal DRC rules from a KLayout .drc deck.

    Never fabricates values for dynamic Ruby expressions, loops, or macros.
    """
    text = drc_text or ""
    lines = text.splitlines()
    # Strip full-line Ruby comments for safe regex scanning while preserving line numbers
    clean_lines = [("" if ln.lstrip().startswith("#") else ln.split("#", 1)[0]) for ln in lines]
    clean_text = "\n".join(clean_lines)

    var_to_ld: dict[str, str] = {}
    for m in _INPUT_VAR_RE.finditer(clean_text):
        var_name = m.group(1)
        l_num = int(m.group(2))
        d_num = int(m.group(3)) if m.group(3) is not None else 0
        var_to_ld[var_name] = "%d/%d" % (l_num, d_num)

    constants: dict[str, float] = {}
    for m in _CONST_NUM_RE.finditer(clean_text):
        cname = m.group(1)
        try:
            val = float(m.group(2))
            if ".nm" in m.group(0):
                val *= 0.001
            constants[cname] = val
        except ValueError:
            pass

    rules: list[dict[str, Any]] = []
    seen_sigs: set[tuple[Any, ...]] = set()
    dynamic_unparsed = 0

    for line_no, ln in enumerate(clean_lines, start=1):
        if not ln.strip():
            continue
        if _DYNAMIC_HINT_RE.match(ln):
            dynamic_unparsed += 1
        out_m = _OUTPUT_RE.search(ln)
        rule_id = out_m.group(1).strip() if out_m else ""
        rule_desc = (out_m.group(2) or "").strip() if out_m else ""

        for kind, pat in _RULE_PATTERNS:
            for m in pat.finditer(ln):
                groups = [g for g in m.groups() if g is not None]
                if not groups:
                    continue
                primary_var = groups[0]
                primary_ld = var_to_ld.get(primary_var, "")
                secondary_var = ""
                secondary_ld = ""
                val_expr = ""
                if kind in ("enclosure", "separation", "overlap"):
                    if len(groups) >= 3:
                        secondary_var = groups[1]
                        secondary_ld = var_to_ld.get(secondary_var, "")
                        val_expr = groups[2]
                else:
                    if len(groups) >= 2:
                        val_expr = groups[1]

                val = _eval_literal_um(val_expr, constants)
                if val is None or val <= 0 or not primary_ld:
                    dynamic_unparsed += 1
                    continue

                sig = (kind, primary_ld, secondary_ld, val, rule_id)
                if sig in seen_sigs:
                    continue
                seen_sigs.add(sig)
                entry: dict[str, Any] = {
                    "kind": kind,
                    "layer": primary_ld,
                    "layer_var": primary_var,
                    "rule_id": rule_id or ("%s_%s" % (kind.upper(), primary_ld.replace("/", "_"))),
                    "description": rule_desc,
                    "source_file": source_file,
                    "line": line_no,
                }
                if kind == "min_area":
                    entry["value_um2"] = val
                else:
                    entry["value_um"] = val
                if secondary_ld:
                    entry["inner_layer" if kind == "enclosure" else "other_layer"] = secondary_ld
                    entry["other_var"] = secondary_var
                rules.append(entry)

    return {
        "ok": True,
        "source_file": source_file,
        "layer_bindings": var_to_ld,
        "rules": rules,
        "rule_count": len(rules),
        "dynamic_unparsed_count": dynamic_unparsed,
    }


def parse_drc_file(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": ".drc 文件不存在: %s" % p, "layer_bindings": {}, "rules": [], "rule_count": 0, "dynamic_unparsed_count": 0}
    return parse_drc_rules_conservative(p.read_text(encoding="utf-8", errors="replace"), source_file=p.name)


def build_stack_spec_summary(
    layers: dict[str, dict[str, Any]],
    rules: list[dict[str, Any]],
) -> dict[str, Any]:
    """Derive a klink.process_stack.StackSpec-compatible summary from parsed layer names & enclosure rules.

    Note: via_cell is left empty unless declared explicitly in a project tech JSON, so routers
    never guess customer via cells.
    """
    conductors: list[dict[str, str]] = []
    vias_detected: list[dict[str, str]] = []
    for ld, info in layers.items():
        name = str(info.get("name") or "").strip()
        if not name:
            continue
        if _VIA_NAME_RE.match(name):
            vias_detected.append({"via_layer": ld, "name": name})
        elif _METAL_NAME_RE.match(name):
            conductors.append({"layer": ld, "role": name, "prefer": "signal"})

    # Infer conductor <-> via <-> conductor pairs from explicit enclosure rules if two metals enclose the same via
    via_to_metals: dict[str, list[str]] = {}
    for r in rules:
        if r.get("kind") == "enclosure" and r.get("layer") and r.get("inner_layer"):
            via_to_metals.setdefault(str(r["inner_layer"]), [])
            if str(r["layer"]) not in via_to_metals[str(r["inner_layer"])]:
                via_to_metals[str(r["inner_layer"])].append(str(r["layer"]))

    inferred_vias: list[dict[str, str]] = []
    for v_ld, metals in via_to_metals.items():
        if len(metals) >= 2:
            inferred_vias.append(
                {
                    "from": metals[0],
                    "via_layer": v_ld,
                    "to": metals[1],
                    "via_cell": "",
                    "inferred_from": "drc_enclosure",
                }
            )

    return {
        "conductors": conductors,
        "vias": inferred_vias,
        "via_layers": vias_detected,
        "order": [c["layer"] for c in conductors],
    }


def _file_sha12(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


def discover_and_ingest_tech(
    *,
    layout_path: str = "",
    live_display_list: Optional[list[dict[str, Any]]] = None,
    explicit_lyp: str = "",
    explicit_drc: str = "",
    explicit_lyt: str = "",
) -> dict[str, Any]:
    """Discover and fuse live KLayout layer styles + project .lyt/.lyp/.drc files into one TechStackProfile."""
    layers: dict[str, dict[str, Any]] = {}
    name_to_ld: dict[str, str] = {}
    rules: list[dict[str, Any]] = []
    sources: list[dict[str, str]] = []
    tech_meta: dict[str, Any] = {}
    dynamic_unparsed = 0
    project_drc_files: list[str] = []

    # 1. Seed from live KLayout layer.display_list (already loaded in the GUI)
    for item in live_display_list or []:
        if not isinstance(item, dict):
            continue
        ld = _clean_source_ld(str(item.get("source") or item.get("ld") or ""))
        if not ld and item.get("layer") is not None:
            l_val = int(item["layer"])
            d_val = int(item.get("datatype", 0))
            if l_val < 0 or d_val < 0:
                continue  # Skip KLayout .lyp group header nodes (-1/-1)
            ld = "%d/%d" % (l_val, d_val)
        if not ld:
            continue
        name = str(item.get("name") or "").strip()
        layers[ld] = {
            "ld": ld,
            "name": name or ld,
            "group": str(item.get("group") or ""),
            "frame_color": str(item.get("frame_color") or item.get("color") or ""),
            "fill_color": str(item.get("fill_color") or ""),
            "visible": bool(item.get("visible", True)),
            "source_file": "klayout_live",
        }
        if name:
            name_to_ld[name.lower()] = ld
            short_tok = re.split(r"[\s\-—:(（]+", name)[0].strip().lower()
            if short_tok and len(short_tok) >= 2 and short_tok not in name_to_ld:
                name_to_ld[short_tok] = ld

    # 2. Discover project-local .lyt / .lyp / .drc / klayout_tech.json safely inside inferred project root
    lyt_paths: list[Path] = []
    lyp_paths: list[Path] = []
    drc_paths: list[Path] = []
    tech_json_paths: list[Path] = []

    root: Optional[Path] = None
    if layout_path and layout_path != "unsaved":
        try:
            from project_files import find_project_root

            root = find_project_root(layout_path)
        except Exception:
            root = None

    def _add_if_file(raw: str, bucket: list[Path]) -> None:
        if not raw:
            return
        p = Path(raw)
        if not p.is_absolute() and root is not None:
            p = root / p
        if p.is_file() and p not in bucket:
            bucket.append(p)

    _add_if_file(explicit_lyt, lyt_paths)
    _add_if_file(explicit_lyp, lyp_paths)
    _add_if_file(explicit_drc, drc_paths)

    _TECH_SUBDIR_WHITELIST = {"tech", "technology", "pdk", "drc", "rules", "klayout", "lyp", "layermap", "layers"}

    def _scan_dir_for_tech_files(directory: Path) -> None:
        if not directory.is_dir():
            return
        try:
            entries = sorted(directory.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            return
        for entry in entries:
            if not entry.is_file():
                continue
            try:
                if entry.stat().st_size > 2_000_000:
                    continue
            except OSError:
                continue
            suf = entry.suffix.lower()
            if suf == ".lyt" and entry not in lyt_paths:
                lyt_paths.append(entry)
            elif suf == ".lyp" and entry not in lyp_paths:
                lyp_paths.append(entry)
            elif suf in (".drc", ".lydrc") and entry not in drc_paths:
                drc_paths.append(entry)
            elif entry.name.lower() in ("klayout_tech.json", "tech_profile.json") and entry not in tech_json_paths:
                tech_json_paths.append(entry)

    if root is not None and root.is_dir():
        _scan_dir_for_tech_files(root)
        # Only recurse into whitelisted tech subdirectories for genuine project roots (never Downloads/Desktop!)
        is_generic = False
        try:
            from project_files import _is_generic_dir, _is_unorganized_dir

            is_generic = bool(_is_generic_dir(root) or _is_unorganized_dir(root))
        except Exception:
            is_generic = root.name.lower() in ("downloads", "desktop", "documents", "tmp", "temp")
        if not is_generic:
            try:
                for sub in sorted(root.iterdir(), key=lambda x: x.name.lower()):
                    if sub.is_dir() and sub.name.lower() in _TECH_SUBDIR_WHITELIST:
                        _scan_dir_for_tech_files(sub)
                        # Support depth 2 inside tech/<pdk_name>/ or pdk/klayout/
                        try:
                            for sub2 in sorted(sub.iterdir(), key=lambda x: x.name.lower()):
                                if sub2.is_dir() and not sub2.name.startswith("."):
                                    _scan_dir_for_tech_files(sub2)
                        except OSError:
                            pass
            except OSError:
                pass

    # Also inspect KLayout global tech directory when an explicit technology name matches
    klayout_tech_roots = [Path.home() / "KLayout" / "tech", Path.home() / ".klayout" / "tech"]
    for t_root in klayout_tech_roots:
        if not t_root.is_dir():
            continue
        # Only attach global KLayout tech files if a project .lyt names it or an explicit .lyt wasn't found locally
        if lyt_paths:
            break
        # Check if layout directory name matches a named KLayout technology folder
        hint_name = (root.name.lower() if root is not None else "")
        if hint_name:
            cand_dir = t_root / hint_name
            if cand_dir.is_dir():
                _scan_dir_for_tech_files(cand_dir)

    # Parse .lyt first (may point to a .lyp file)
    for lyt_p in lyt_paths[:3]:
        parsed = parse_lyt_file(lyt_p)
        if parsed.get("ok"):
            tech_meta.update({k: v for k, v in parsed.items() if v not in (None, "") and k != "ok"})
            sources.append({"kind": "lyt", "file": lyt_p.name, "sha": _file_sha12(lyt_p)})
            linked_lyp = str(parsed.get("layer_properties_file") or "").strip()
            if linked_lyp:
                cand = Path(linked_lyp)
                if not cand.is_absolute():
                    cand = lyt_p.parent / cand
                if cand.is_file() and cand not in lyp_paths:
                    lyp_paths.insert(0, cand)

    # Parse .lyp files
    for lyp_p in lyp_paths[:4]:
        parsed = parse_lyp_file(lyp_p)
        if parsed.get("ok"):
            sources.append({"kind": "lyp", "file": lyp_p.name, "sha": _file_sha12(lyp_p)})
            for ld, rec in parsed["layers"].items():
                layers[ld] = rec
            for nm, ld in parsed["name_to_ld"].items():
                name_to_ld[nm] = ld

    # Parse .drc files conservatively
    for drc_p in drc_paths[:4]:
        parsed = parse_drc_file(drc_p)
        if parsed.get("ok"):
            rel_name = drc_p.name
            if root is not None:
                try:
                    rel_name = str(drc_p.relative_to(root)).replace("\\", "/")
                except ValueError:
                    rel_name = drc_p.name
            project_drc_files.append(rel_name)
            sources.append({"kind": "drc", "file": rel_name, "sha": _file_sha12(drc_p)})
            rules.extend(parsed["rules"])
            dynamic_unparsed += int(parsed.get("dynamic_unparsed_count") or 0)
            for var_name, ld in parsed["layer_bindings"].items():
                if ld not in layers:
                    layers[ld] = {
                        "ld": ld,
                        "name": var_name,
                        "group": "DRC",
                        "frame_color": "",
                        "fill_color": "",
                        "visible": True,
                        "source_file": rel_name,
                    }
                if var_name.lower() not in name_to_ld:
                    name_to_ld[var_name.lower()] = ld

    # Explicit user JSON overrides (highest precedence, never overwritten)
    explicit_stack: Optional[dict[str, Any]] = None
    for jp in tech_json_paths[:2]:
        try:
            jdata = json.loads(jp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(jdata, dict):
            continue
        sources.append({"kind": "tech_json", "file": jp.name, "sha": _file_sha12(jp)})
        if isinstance(jdata.get("layers"), dict):
            for k, v in jdata["layers"].items():
                if isinstance(v, str) and _clean_source_ld(v):
                    ld = _clean_source_ld(v)
                    layers[ld] = {
                        "ld": ld,
                        "name": str(k),
                        "group": "TECH_JSON",
                        "frame_color": "",
                        "fill_color": "",
                        "visible": True,
                        "source_file": jp.name,
                    }
                    name_to_ld[str(k).lower()] = ld
        if isinstance(jdata.get("stack"), dict):
            explicit_stack = jdata["stack"]

    stack = explicit_stack or build_stack_spec_summary(layers, rules)

    return {
        "ok": True,
        "tech_meta": tech_meta,
        "sources": sources,
        "layer_count": len(layers),
        "layers": layers,
        "name_to_ld": name_to_ld,
        "rules": rules[:120],
        "rule_count": len(rules),
        "dynamic_unparsed_count": dynamic_unparsed,
        "project_drc_files": project_drc_files,
        "stack": stack,
    }


def resolve_layer_name(raw_spec: str, tech_profile: Optional[dict[str, Any]]) -> str:
    """Resolve physical layer name ('M1', 'VIA1') -> 'L/D' using discovered or imported tech profile."""
    s = str(raw_spec or "").strip()
    if not s:
        return ""
    ld = _clean_source_ld(s)
    if ld:
        return ld
    if not isinstance(tech_profile, dict):
        return ""
    low = s.lower()
    n2l = tech_profile.get("name_to_ld")
    if isinstance(n2l, dict):
        hit = n2l.get(low)
        if hit:
            return str(hit)
    layers = tech_profile.get("layers")
    if isinstance(layers, dict):
        for k_ld, info in layers.items():
            if not isinstance(info, dict):
                continue
            nm = str(info.get("name") or "").strip()
            if not nm:
                continue
            if nm.lower() == low:
                return _clean_source_ld(str(info.get("ld") or k_ld)) or str(k_ld)
            short_tok = re.split(r"[\s\-—:(（]+", nm)[0].strip().lower()
            if short_tok and len(short_tok) >= 2 and short_tok == low:
                return _clean_source_ld(str(info.get("ld") or k_ld)) or str(k_ld)
    return ""


def format_tech_summary_for_context(profile: Optional[dict[str, Any]], *, max_layers: int = 16, max_rules: int = 8) -> str:
    """Compact deterministic one-line-per-aspect summary for <workspace_context>."""
    if not isinstance(profile, dict) or not profile.get("layers"):
        return ""
    parts: list[str] = []
    layers = profile.get("layers") or {}
    named = [
        "%s=%s" % (ld, info.get("name"))
        for ld, info in list(layers.items())[:max_layers]
        if isinstance(info, dict) and info.get("name") and info.get("name") != ld
    ]
    if named:
        parts.append("known_layer_names: " + ", ".join(named))
    drc_files = profile.get("project_drc_files") or []
    if drc_files:
        parts.append("project_drc_files: " + ", ".join(drc_files[:4]))
    rules = profile.get("rules") or []
    if rules:
        r_strs = []
        for r in rules[:max_rules]:
            val = r.get("value_um") if r.get("value_um") is not None else r.get("value_um2")
            unit = "µm²" if r.get("kind") == "min_area" else "µm"
            r_strs.append("%s(%s %s %s%s)" % (r.get("rule_id"), r.get("layer"), r.get("kind"), val, unit))
        parts.append("extracted_drc_rules: " + "; ".join(r_strs))
    return "\n".join(parts)
