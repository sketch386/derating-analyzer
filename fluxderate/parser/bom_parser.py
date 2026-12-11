"""Shared BOM parser: CSV, Excel .xlsx (openpyxl, optional) and .xls (xlrd, optional).
Auto-detects columns from many header spellings; a user mapping {field: column header} overrides.
Used by derating, datasheet lookup and the EEE (triple-E) compliance tab."""
from __future__ import annotations
import csv, io, os, re
from typing import Dict, List, Optional, Tuple
from ..model import BomLine, Component, Netlist
from ..units import parse_with_unit
from .netlist_parser import read_text

FIELDS = ["refdes", "quantity", "value", "mpn", "manufacturer", "description", "comment", "type", "package",
          "rated_voltage", "rated_power", "rated_current", "max_temp"]

ALIASES = {
    "refdes": ["refdes", "ref des", "reference", "references", "designator", "designators", "ref", "reference designator", "parts", "part reference"],
    "quantity": ["quantity", "qty", "qnty", "count", "quan"],
    "value": ["value", "val", "device value"],
    "mpn": ["mpn", "manufacturer part number", "manufacturer part no", "mfr part number", "mfg part number", "mfr pn", "mfg pn",
            "manufacturer pn", "part number", "partnumber", "part no", "pn", "p/n", "mfr part #", "manufacturer part #", "manufacturer_part_number"],
    "manufacturer": ["manufacturer", "mfr", "mfg", "manufacturer name", "vendor", "manufacturer 1", "mfr name", "supplier"],
    "description": ["description", "desc", "part description"],
    "comment": ["comment", "comments"],
    "type": ["type", "part type", "category", "class", "part category", "component type"],
    "package": ["package", "footprint", "case", "pcb footprint", "case/package"],
    "rated_voltage": ["rated voltage", "voltage rating", "max voltage", "vmax", "voltage", "rated v", "v rating", "voltage rated", "working voltage"],
    "rated_power": ["rated power", "power rating", "max power", "pmax", "power", "rated w", "wattage", "p rating"],
    "rated_current": ["rated current", "current rating", "max current", "imax", "current", "rated a", "i rating"],
    "max_temp": ["max temp", "max temperature", "tmax", "temp max", "max operating temp", "rated temp", "temperature rating", "tj max", "max temp (c)"],
}
# priority for finding an MPN
MPN_COLS_PRIORITY = ["mpn", "comment", "description"]


def _norm_hdr(h: str) -> str:
    return re.sub(r"[\s_\-]+", " ", str(h or "").strip().lower())


def detect_columns(headers: List[str]) -> Dict[str, int]:
    """Return {field: column index}. Exact alias match first, then 'contains' fallback."""
    nh = [_norm_hdr(h) for h in headers]
    found: Dict[str, int] = {}
    used = set()
    for f in FIELDS:
        for a in ALIASES[f]:
            if a in nh and nh.index(a) not in used:
                found[f] = nh.index(a); used.add(nh.index(a)); break
    for f in FIELDS:
        if f in found: continue
        for a in ALIASES[f]:
            for i, h in enumerate(nh):
                if i not in used and h and (a == h or (len(a) > 4 and a in h)):
                    found[f] = i; used.add(i); break
            if f in found: break
    return found


def read_table(path: str, sheet: Optional[str] = None) -> Tuple[List[str], List[List[str]]]:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xlsx" or ext == ".xlsm":
        try:
            import openpyxl
        except ImportError:
            raise RuntimeError("Reading .xlsx needs the optional package openpyxl (pip install openpyxl). Export the BOM as CSV instead, or install openpyxl.")
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb[sheet] if sheet else wb.worksheets[0]
        rows = [[("" if c is None else str(c).strip()) for c in r] for r in ws.iter_rows(values_only=True)]
    elif ext == ".xls":
        try:
            import xlrd
        except ImportError:
            raise RuntimeError("Reading old .xls needs the optional package xlrd (pip install xlrd). Save the file as .xlsx or CSV instead.")
        wb = xlrd.open_workbook(path)
        ws = wb.sheet_by_name(sheet) if sheet else wb.sheet_by_index(0)
        rows = [[str(ws.cell_value(r, c)).strip() for c in range(ws.ncols)] for r in range(ws.nrows)]
    else:
        text = read_text(path)
        sample = text[:3000]
        delim = "\t" if sample.count("\t") > sample.count(",") else (";" if sample.count(";") > sample.count(",") else ",")
        rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return [], []
    # header row = first row with >= 2 recognisable aliases (BOM exports often have title rows)
    hdr_i = 0
    for i, r in enumerate(rows[:15]):
        if len(detect_columns(r)) >= 2:
            hdr_i = i; break
    return rows[hdr_i], rows[hdr_i + 1:]


def expand_refdes(text: str) -> List[str]:
    """'C1, C2 C5-C8' -> [C1,C2,C5,C6,C7,C8]"""
    out: List[str] = []
    for tok in re.split(r"[,\s;]+", text.strip()):
        if not tok: continue
        m = re.match(r"^([A-Za-z]+)(\d+)\s*[-–~]\s*(?:([A-Za-z]+))?(\d+)$", tok)
        if m and (not m.group(3) or m.group(3) == m.group(1)):
            a, b = int(m.group(2)), int(m.group(4))
            if 0 <= b - a < 500:
                out += [f"{m.group(1)}{n}" for n in range(a, b + 1)]
                continue
        out.append(tok)
    return out


_VALUE_LIKE = re.compile(r"^(?:\d+(?:\.\d+)?\s*(?:[pnuµmkMG]?[FHΩ]|[pnuµmkMG]?(?:ohm|R)|%|V|W|A)\S*|\d+[RKMrkm]\d*|\d{4,5}|[0-9]+(?:\.[0-9]+)?)$")
_SKIP_WORDS = {"RESISTOR", "CAPACITOR", "INDUCTOR", "CERAMIC", "TANTALUM", "ELECTROLYTIC", "DIODE", "CONNECTOR", "HEADER", "THICK", "FILM",
               "SMD", "SMT", "CHIP", "RES", "CAP", "IND", "FERRITE", "BEAD", "LED", "MOSFET", "TRANSISTOR", "OPAMP", "AMPLIFIER", "REGULATOR", "CONVERTER",
               "IC", "VOLTAGE", "TOLERANCE", "DATASHEET", "REV", "NOTE", "WITH", "FOR", "THE", "AND", "PIN", "RATED", "X7R", "X5R", "C0G", "NP0", "Y5V"}


def extract_mpn_candidate(text: str) -> str:
    """Pick the most MPN-like token from free text (Comment/Description). Requires letters+digits and length>=4."""
    best, best_score = "", 0
    for tok in re.split(r"[\s,;()]+", text or ""):
        t = tok.strip(".:")
        if len(t) < 4 or len(t) > 40: continue
        if t.upper() in _SKIP_WORDS: continue
        if not (re.search(r"[A-Za-z]", t) and re.search(r"\d", t)): continue
        if _VALUE_LIKE.match(t): continue
        if re.match(r"^\d+(?:\.\d+)?[a-zA-Zµ]{1,3}$", t): continue     # 100nF, 50V, 10uF, 0603 etc.
        if re.match(r"^(?:0201|0402|0603|0805|1206|1210|1812|2010|2512|SOT\d+|SOIC\d*|TSSOP\d*|QFN\d*|SOD\d+|SMA|SMB|SMC)$", t, re.I): continue
        score = len(t) + (3 if re.search(r"[A-Za-z]{2,}\d{2,}", t) else 0)
        if score > best_score:
            best, best_score = t, score
    return best


def _unit(v: str, letters: str):
    return parse_with_unit(v, letters) if v else None


def parse_bom_rows(headers: List[str], rows: List[List[str]], mapping: Optional[Dict[str, str]] = None) -> Tuple[List[BomLine], Dict[str, int], List[str]]:
    """mapping: optional {field: header text} override. Returns (lines, column index map, warnings)."""
    cols = detect_columns(headers)
    warnings: List[str] = []
    if mapping:
        nh = [_norm_hdr(h) for h in headers]
        for f, h in mapping.items():
            if h == "" or h is None:
                cols.pop(f, None)
            elif _norm_hdr(h) in nh:
                cols[f] = nh.index(_norm_hdr(h))
    if "refdes" not in cols and "mpn" not in cols and "value" not in cols:
        warnings.append("Could not find RefDes / MPN / Value columns - use the column mapping.")
    extra_cols = [i for i in range(len(headers)) if i not in cols.values()]
    lines: List[BomLine] = []
    for n, r in enumerate(rows, 1):
        g = lambda f: (r[cols[f]].strip() if f in cols and cols[f] < len(r) else "")
        bl = BomLine(line_no=n)
        bl.refdes = expand_refdes(g("refdes")) if g("refdes") else []
        q = g("quantity")
        try:
            bl.quantity = int(float(q)) if q else (len(bl.refdes) or 1)
        except ValueError:
            bl.quantity = len(bl.refdes) or 1
        bl.value, bl.manufacturer, bl.description, bl.comment = g("value"), g("manufacturer"), g("description"), g("comment")
        bl.type, bl.package = g("type"), g("package")
        bl.rated_voltage = _unit(g("rated_voltage"), "V")
        bl.rated_power = _unit(g("rated_power"), "W")
        bl.rated_current = _unit(g("rated_current"), "A")
        bl.max_temp = _unit(g("max_temp"), "C")
        bl.mpn = g("mpn")
        if bl.mpn:
            bl.mpn_source = "MPN column"
        else:
            for src in ("comment", "description", "value"):
                c = extract_mpn_candidate(g(src))
                if c:
                    bl.mpn, bl.mpn_source, bl.mpn_guessed = c, src.capitalize() + " (extracted)", True
                    break
        bl.extra = {headers[i]: r[i] for i in extra_cols if i < len(r) and r[i]}
        if not (bl.refdes or bl.mpn or bl.value or bl.description):
            continue
        lines.append(bl)
    return lines, cols, warnings


def parse_bom(path: str, mapping: Optional[Dict[str, str]] = None, sheet: Optional[str] = None) -> Tuple[List[BomLine], Dict[str, int], List[str]]:
    hdr, rows = read_table(path, sheet)
    if not hdr:
        return [], {}, ["BOM file is empty"]
    return parse_bom_rows(hdr, rows, mapping)


def list_headers(path: str, sheet: Optional[str] = None) -> List[str]:
    return read_table(path, sheet)[0]


# --- classification -------------------------------------------------------------------------
_PREFIX = [("FB", "ferrite"), ("TP", "testpoint"), ("SW", "switch"), ("LED", "led"), ("RN", "resistor"), ("RV", "varistor"), ("PS", "ic"),
           ("R", "resistor"), ("C", "capacitor"), ("L", "inductor"), ("D", "diode"), ("Q", "transistor"), ("U", "ic"), ("IC", "ic"),
           ("J", "connector"), ("P", "connector"), ("CN", "connector"), ("X", "connector"), ("K", "relay"), ("F", "fuse"), ("Y", "crystal"),
           ("T", "transformer"), ("Z", "diode"), ("H", "mechanical"), ("MH", "mechanical"), ("FID", "mechanical")]
_TYPE_WORDS = [("resistor", "resistor"), ("capacitor", "capacitor"), ("inductor", "inductor"), ("ferrite", "ferrite"), ("bead", "ferrite"),
               ("diode", "diode"), ("led", "led"), ("mosfet", "transistor"), ("transistor", "transistor"), ("connector", "connector"), ("header", "connector"),
               ("relay", "relay"), ("fuse", "fuse"), ("crystal", "crystal"), ("regulator", "ic"), ("amplifier", "ic"), ("op-amp", "ic"), ("opamp", "ic"),
               ("converter", "ic"), ("microcontroller", "ic"), ("integrated", "ic"), ("ic", "ic"), ("transformer", "transformer"), ("switch", "switch")]


def classify(refdes: str, type_text: str = "", description: str = "") -> str:
    t = (type_text or "").lower()
    for w, cat in _TYPE_WORDS:
        if re.search(r"\b" + re.escape(w) + r"s?\b", t):
            return cat
    m = re.match(r"^([A-Za-z]+)", refdes)
    pre = m.group(1).upper() if m else ""
    for p, cat in _PREFIX:
        if pre == p:
            return cat
    for p, cat in _PREFIX:
        if pre.startswith(p):
            return cat
    d = (description or "").lower()
    for w, cat in _TYPE_WORDS:
        if re.search(r"\b" + re.escape(w) + r"s?\b", d):
            return cat
    return "unknown"


def merge_components(netlist: Optional[Netlist], bom: List[BomLine]) -> Dict[str, Component]:
    """One Component per refdes (netlist ∪ BOM refdes)."""
    comps: Dict[str, Component] = {}
    for bl in bom:
        for rd in bl.refdes:
            c = Component(refdes=rd, value=bl.value, mpn=bl.mpn, manufacturer=bl.manufacturer,
                          description=bl.description or bl.comment, type=bl.type, package=bl.package,
                          rated_voltage=bl.rated_voltage, rated_power=bl.rated_power, rated_current=bl.rated_current,
                          max_temp=bl.max_temp, bom_line=bl.line_no)
            comps[rd] = c
    if netlist:
        for rd, nc in netlist.components.items():
            c = comps.get(rd)
            if c is None:
                c = Component(refdes=rd, value=nc.get("comment", ""))
                comps[rd] = c
            c.footprint = nc.get("footprint", "")
            if not c.value:
                c.value = nc.get("comment", "")
            if not c.package:
                c.package = c.footprint
    for c in comps.values():
        c.category = classify(c.refdes, c.type, c.description)
        if not c.mpn and c.value and c.category in ("ic", "transistor", "diode") and extract_mpn_candidate(c.value):
            c.mpn = extract_mpn_candidate(c.value)
    return comps
