"""Engineering-value parsing helpers (resistance, capacitance, V, W, A, temperature)."""
from __future__ import annotations
import re
from typing import Optional

_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "R": 1.0}
_NUM = r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?"


def parse_number(text) -> Optional[float]:
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    m = re.search(_NUM, str(text).replace(",", ""))
    return float(m.group(0)) if m else None


def parse_with_unit(text, unit_letters: str) -> Optional[float]:
    """Parse '50V', '0.125 W', '1/8W', '500mW', '2A', '150C', '3V3' into base units. unit_letters e.g. 'V', 'W', 'A', 'C'."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip().replace("µ", "u").replace("μ", "u").replace("°", "")
    if not s:
        return None
    m = re.match(r"^\s*(\d+)\s*/\s*(\d+)\s*([a-zA-Z]*)", s)       # fractions like 1/8W
    if m:
        return float(m.group(1)) / float(m.group(2))
    m = re.match(r"^\s*(" + _NUM + r")\s*([pnumkMG]?)\s*(?:" + unit_letters + r")?\b", s)
    if m:
        val = float(m.group(1))
        pre = m.group(2)
        # a bare 'M' with W would be milli? treat 'm' only as milli
        return val * _SI.get(pre, 1.0)
    return None


def parse_resistance(text) -> Optional[float]:
    """'10k' -> 10000, '4R7' -> 4.7, '0R' -> 0, '2.2M', '100', '10 kOhm'."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip().replace("Ω", "").replace("ohms", "").replace("ohm", "").replace(" ", "").replace(",", "")
    m = re.match(r"^(\d+)([RrKkMm])(\d+)$", s)       # 4R7, 2k2
    if m:
        mult = {"R": 1, "K": 1e3, "M": 1e6}[m.group(2).upper()]
        return float(m.group(1) + "." + m.group(3)) * mult
    m = re.match(r"^(" + _NUM + r")([RrKkMm]?)", s)
    if m:
        mult = {"": 1, "R": 1, "K": 1e3, "M": 1e6}[m.group(2).upper()]
        return float(m.group(1)) * mult
    return None


def parse_capacitance(text) -> Optional[float]:
    s = str(text or "").strip().replace("µ", "u").replace("μ", "u").replace(" ", "")
    m = re.match(r"^(" + _NUM + r")([pnum]?)F?", s, re.I)
    if m and re.search(r"[pnumPNUM]?F", s, re.I) or (m and m.group(2)):
        mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0}[m.group(2).lower()]
        return float(m.group(1)) * mult
    return None


def fmt(v, digits=4) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return f"{v:.{digits}g}"
