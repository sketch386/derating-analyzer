"""Conservative absolute-maximum-ratings extraction from datasheet PDF text (offline).
Backends (first available): pdfplumber -> pypdf -> pdftotext CLI. If none exists the app treats ratings as manual entry."""
from __future__ import annotations
import re, shutil, subprocess
from dataclasses import dataclass
from typing import List, Optional, Tuple


class NoPdfBackend(RuntimeError):
    pass


@dataclass
class ParsedValue:
    param: str
    value: float
    unit: str
    page: int
    snippet: str
    confidence: str      # 'medium' | 'low'
    note: str = ""


def read_pages(path: str) -> Tuple[List[str], str]:
    try:
        import pdfplumber
        pages = []
        with pdfplumber.open(path) as pdf:
            for pg in pdf.pages:
                txt = pg.extract_text() or ""
                try:
                    for tb in pg.extract_tables() or []:
                        for row in tb:
                            cells = [(c or "").replace("\n", " ").strip() for c in row]
                            line = " ".join(c for c in cells if c)
                            if line and line not in txt:
                                txt += "\n" + line
                except Exception:
                    pass
                pages.append(txt)
        return pages, "pdfplumber"
    except ImportError:
        pass
    try:
        from pypdf import PdfReader
        r = PdfReader(path)
        return [(p.extract_text() or "") for p in r.pages], "pypdf"
    except ImportError:
        pass
    exe = shutil.which("pdftotext")
    if exe:
        out = subprocess.run([exe, "-layout", path, "-"], capture_output=True, text=True, timeout=120).stdout
        return out.split("\f"), "pdftotext"
    raise NoPdfBackend("No PDF text backend installed (pip install pdfplumber, or pypdf). Enter ratings manually.")


_MINUS = str.maketrans({"−": "-", "–": "-", "—": "-", "±": "±", "µ": "u", "μ": "u", "℃": "°C"})
_NUM = re.compile(r"(?<![\w.])([-+±]?\s?\d+(?:\.\d+)?)")
_UNIT = re.compile(r"(?<![A-Za-z])(mV|kV|V|mA|uA|A|mW|W|°\s?C|C)(?![A-Za-z])")
_SCALE = {"mV": 1e-3, "kV": 1e3, "V": 1.0, "mA": 1e-3, "uA": 1e-6, "A": 1.0, "mW": 1e-3, "W": 1.0, "°C": 1.0, "C": 1.0}
_CLASS = {"mV": "V", "kV": "V", "V": "V", "mA": "A", "uA": "A", "A": "A", "mW": "W", "W": "W", "°C": "C", "C": "C"}

SPECS = [
    ("Vds_max", "V", r"drain[-\s]*(?:to[-\s]*)?source\s+voltage|\bV\s?DSS?\b"),
    ("Vgs_max", "V", r"gate[-\s]*(?:to[-\s]*)?source\s+voltage|\bV\s?GSS?\b"),
    ("Id_max", "A", r"continuous\s+drain\s+current|drain\s+current|\bI\s?D\b"),
    ("Pd_max", "W", r"(?:total\s+|maximum\s+|continuous\s+)?power\s+dissipation|\bP\s?D\b|\bP\s?tot\b"),
    ("Vce_max", "V", r"collector[-\s]*(?:to[-\s]*)?emitter\s+voltage|\bV\s?CEO\b|\bV\s?CE\b"),
    ("Ic_max", "A", r"collector\s+current|\bI\s?C\b"),
    ("Vcc_max", "V", r"supply\s+voltage|\bV\s?CC\b|\bV\s?DD\b"),
    ("Vin_abs", "V", r"input\s+voltage|\bV\s?IN\b|input\s+pin\s+voltage"),
    ("Vr_max", "V", r"(?:peak\s+)?(?:repetitive\s+)?reverse\s+voltage|\bV\s?RRM\b|blocking\s+voltage"),
    ("If_max", "A", r"(?:average\s+)?forward\s+current|average\s+rectified\s+(?:forward\s+)?current|\bI\s?F(?:\(AV\))?\b"),
    ("Tj_max", "C", r"(?:operating\s+)?junction\s+temperature|\bT\s?J(?:\s?max)?\b"),
]
_SPEC_RE = [(p, u, re.compile(rx, re.I)) for p, u, rx in SPECS]
_SECTION = re.compile(r"absolute\s+maximum\s+ratings?", re.I)
_STOP = re.compile(r"recommended\s+operating|electrical\s+characteristics|thermal\s+(?:information|characteristics|resistance)|esd\s+ratings?", re.I)


def _numbers_with_units(text: str, want_class: str):
    text = text.translate(_MINUS)
    units = [(m.start(), m.end(), m.group(1).replace(" ", "")) for m in _UNIT.finditer(text)]
    vals = []
    for m in _NUM.finditer(text):
        raw = m.group(1).replace(" ", "").replace("±", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        unit = None
        for (s, e, u) in units:
            if s >= m.end() - 0 and s - m.end() <= 3:
                unit = u; break
        if unit is None:
            for (s, e, u) in units:
                if s >= m.end():
                    unit = u; break
        if unit and _CLASS.get(unit) == want_class:
            vals.append(v * _SCALE[unit])
    return vals


def _window_lines(pages: List[str]):
    """Yield (page_no, line, in_section) for the abs-max section; fall back to whole document (low confidence)."""
    found = False
    for pi, txt in enumerate(pages):
        lines = [l.strip() for l in txt.translate(_MINUS).splitlines()]
        start = None
        for i, l in enumerate(lines):
            if _SECTION.search(l):
                start = i
                break
        if start is None:
            continue
        found = True
        count = 0
        for l in lines[start + 1:]:
            if _STOP.search(l) and count > 2:
                break
            count += 1
            yield pi + 1, l, True
        # table continues onto the next page
        if pi + 1 < len(pages) and count >= len(lines) - start - 1:
            for l in [x.strip() for x in pages[pi + 1].translate(_MINUS).splitlines()][:25]:
                if _STOP.search(l):
                    break
                yield pi + 2, l, True
    if not found:
        for pi, txt in enumerate(pages):
            for l in txt.translate(_MINUS).splitlines():
                yield pi + 1, l.strip(), False


def extract_abs_max(pages: List[str]) -> List[ParsedValue]:
    best = {}
    seen_vals = {}
    lines = list(_window_lines(pages))
    for idx, (pg, line, in_sec) in enumerate(lines):
        if not line:
            continue
        for param, cls, rx in _SPEC_RE:
            ms = list(rx.finditer(line))
            if not ms:
                continue
            tail = line[ms[-1].end():]
            vals = _numbers_with_units(tail, cls)
            snippet = line
            if not vals and idx + 1 < len(lines):               # value wrapped onto next line
                nxt = lines[idx + 1][1]
                vals = _numbers_with_units(nxt, cls)
                snippet = line + " / " + nxt
            if not vals:
                continue
            v = max(vals, key=abs) if cls != "C" else max(vals)
            v = abs(v) if cls in ("V", "A", "W") else v
            seen_vals.setdefault(param, set()).add(round(v, 6))
            if param not in best:
                best[param] = ParsedValue(param, v, cls, pg, snippet[:240], "medium" if in_sec else "low")
    out = []
    for param, pv in best.items():
        if len(seen_vals[param]) > 1:
            pv.confidence = "low"
            pv.note = "multiple different values found in the document (%s) - first one kept" % ", ".join(
                f"{x:g}" for x in sorted(seen_vals[param]))
        out.append(pv)
    return out


def extract_from_pdf(path: str) -> Tuple[List[ParsedValue], str]:
    pages, backend = read_pages(path)
    return extract_abs_max(pages), backend
