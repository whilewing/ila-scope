"""Read-only full column-name candidates; never infer bus indices from WIDTH.

A matching LTX supplies ordered bit names before the first CSV exists. CSV
columns remain reference evidence, not proof of the current programmed design.
The existing capture validator still requires exact columns before publishing.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _net_definition(net: dict) -> tuple[str, int, str] | None:
    name = net.get("name")
    if not isinstance(name, str) or not name:
        return None
    subnets = net.get("subnets", [])
    if not net.get("isBus") and not subnets:
        return name, 1, name
    # Only the actual ordered bit list establishes both endpoints and direction.
    if not isinstance(subnets, list) or not subnets:
        return None
    pattern = re.compile(re.escape(name) + r"\[(-?\d+)\]$")
    indices = []
    for item in subnets:
        m = pattern.fullmatch(str(item.get("name", ""))) if isinstance(item, dict) else None
        if m is None:
            return None
        indices.append(int(m.group(1)))
    if len(indices) < 2 or len(set(indices)) != len(indices):
        return None  # single-bit vector export spelling is not established here
    step = indices[1] - indices[0]
    if step not in (-1, 1) or any(b - a != step for a, b in zip(indices, indices[1:])):
        return None
    return name, len(indices), f"{name}[{indices[0]}:{indices[-1]}]"


def _ltx_definitions(path: str) -> list[dict[str, tuple[int, str]]]:
    p = Path(path)
    if not p.is_file() or p.stat().st_size > 16 * 1024 * 1024:
        return []
    document = json.loads(p.read_text(encoding="utf-8-sig"))
    result = []
    for group in document.get("ltx_root", {}).get("ltx_data", []):
        for core in group.get("debug_cores", []):
            if not str(core.get("type", "")).startswith("ILA_"):
                continue
            definitions = {}
            valid = True
            for pin in core.get("pins", []):
                nets = pin.get("nets", [])
                # Concatenated/multi-net probes do not establish one CSV spelling.
                if len(nets) != 1:
                    valid = False
                    break
                definition = _net_definition(nets[0])
                if definition is None or definition[0] in definitions:
                    valid = False
                    break
                name, width, column = definition
                definitions[name] = (width, column)
            if valid and definitions:
                result.append(definitions)
    return result


def column_choices(scan: dict[str, Any], ltx_file: str,
                   csv_columns: list[str]) -> tuple[dict[str, list[dict]], list[str]]:
    """Bind unique LTX core signatures to scanned cores, with CSV-only fallback.

    LTX cell names need not equal Vivado's hw_ila_N instance names. Match the
    entire exact probe-name/width signature, never core order or name guessing.
    Duplicate matching LTX cores are ambiguous and supply no LTX candidates.
    """
    if not scan.get("ok"):
        return {}, []
    notes = []
    definitions = []
    device = (scan.get("selected_device") or {}).get("name")
    applied = any(x.get("device") == device and x.get("status") == "ok"
                  for x in scan.get("ltx_applied", []))
    if ltx_file and applied:
        try:
            definitions = _ltx_definitions(ltx_file)
        except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
            pass
        if not definitions:
            notes.append("LTX 总线定义未能可靠解析；无对应 CSV 表头的信号请手动填写完整列名。")
    choices = {}
    for core in scan.get("cores", []):
        probes = core.get("probes", [])
        signature = {p["name"]: p.get("width") for p in probes}
        matches = [d for d in definitions if {n: v[0] for n, v in d.items()} == signature]
        definition = matches[0] if len(matches) == 1 else {}
        if len(matches) > 1:
            notes.append(core["name"] + " 对应多个相同 LTX 探针集合，未自动推断总线列名。")
        rows = []
        for probe in probes:
            name, width = probe["name"], probe.get("width")
            if type(width) is not int or not 1 <= width <= 32:
                continue
            column = definition.get(name, (None, None))[1]
            source = "ltx" if column else ""
            if not column:
                found = []
                for value in csv_columns:
                    if value == name:
                        found.append(value)
                        continue
                    match = re.fullmatch(re.escape(name) + r"\[(-?\d+):(-?\d+)\]", value)
                    if match and abs(int(match[1]) - int(match[2])) + 1 == width:
                        found.append(value)
                if len(found) == 1:
                    column, source = found[0], "csv_reference"
            if column:
                rows.append({"probe": name, "value": column, "bits": width,
                             "source": source, "in_csv_header": column in csv_columns})
        choices[core["name"]] = rows
    return choices, notes
