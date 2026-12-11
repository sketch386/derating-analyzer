"""Decide what a dropped/selected file is: netlist, BOM, rails, project, pin names, APL."""
from __future__ import annotations
import os
from .bom_parser import detect_columns, read_table
from .netlist_parser import read_text, detect_format


def sniff_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    name = os.path.basename(path).lower()
    if ext == ".json":
        return "project"
    if ext in (".yaml", ".yml"):
        return "rails"
    if ext in (".net", ".asc", ".tel"):
        return "netlist"
    if ext in (".xlsx", ".xlsm", ".xls"):
        if "apl" in name or "avl" in name:
            return "apl"
        return "bom"
    if ext in (".csv", ".txt", ".tsv"):
        try:
            text = read_text(path)
        except Exception:
            return "unknown"
        fmt = detect_format(text)
        if fmt in ("protel", "telesis"):
            return "netlist"
        first = [h.strip().lower() for h in text.splitlines()[0].replace(";", ",").replace("\t", ",").split(",")] if text.strip() else []
        if "net" in first and ("refdes" in first or "ref des" in first or "reference" in first or "designator" in first) and "pin" in first:
            return "netlist"
        if "refdes" in first and "pin" in first and ("pinname" in first or "pin name" in first):
            return "pin_names"
        if "net" in first and ("voltage" in first or "v" in first):
            return "rails"
        if "apl" in name or "avl" in name or "fff" in name or ("mpn" in first and ("screening level" in first or "approved" in first)):
            return "apl"
        return "bom"
    return "unknown"
