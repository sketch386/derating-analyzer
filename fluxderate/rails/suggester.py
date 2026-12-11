"""Suggest (never apply) rails from net names. Ambiguous names (Vbus, V_IN) get NO voltage guess."""
from __future__ import annotations
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional
from ..model import is_ground_name
from .railmap import Rail, RailMap


@dataclass
class Suggestion:
    net: str
    voltage: Optional[float]
    domain: str
    confidence: str          # high | medium | low | none (none = looks like a supply but no number)
    reason: str

    def to_rail(self, voltage: Optional[float] = None) -> Rail:
        v = self.voltage if voltage is None else voltage
        return Rail(net=self.net, voltage=v, domain=self.domain, source="accepted_suggestion",
                    notes=f"accepted suggestion ({self.reason})")


HINTS = [(re.compile(r"^V_"), "V_ prefix"), (re.compile(r"_BUS|BUS$|^VBUS", re.I), "BUS"), (re.compile(r"_IN$|^VIN|_IN_", re.I), "IN"),
         (re.compile(r"_OUT$|^VOUT|_OUT_", re.I), "OUT"), (re.compile(r"^(?:VCC|VDD|VBAT|VSYS|VREF|VPWR|VSUP|AVDD|DVDD|AVCC|PWR|VEE)", re.I), "supply-like name"),
         (re.compile(r"^[+-]?V[A-Z]", re.I), "starts with V")]

_NEG = re.compile(r"(^-)|NEG|(^N\d)|(\dV?N$)|(_N$)|MINUS", re.I)


def _neg(net: str) -> bool:
    return bool(_NEG.search(net))


def suggest_net(net: str) -> Optional[Suggestion]:
    n = net.strip()
    if is_ground_name(n):
        return Suggestion(net, 0.0, "GND", "high", "ground name")
    sign = -1.0 if _neg(n) else 1.0
    sg = "negative rail (name suggests '-')" if sign < 0 else ""
    # 3V3, 1V8, 5V0, 12V5
    m = re.search(r"(?<![0-9.])(\d{1,2})V(\d{1,2})(?![0-9])", n, re.I)
    if m:
        v = float(f"{m.group(1)}.{m.group(2)}") * sign
        return Suggestion(net, v, _dom(v), "high", f"'{m.group(0)}' reads as {abs(v):g} V" + (f"; {sg}" if sg else ""))
    # 3P3, 1P2
    m = re.search(r"(?<![0-9.])(\d{1,2})P(\d{1,2})(?![0-9])", n, re.I)
    if m:
        v = float(f"{m.group(1)}.{m.group(2)}") * sign
        return Suggestion(net, v, _dom(v), "high", f"'{m.group(0)}' reads as {abs(v):g} V" + (f"; {sg}" if sg else ""))
    # +3.3V, 12V, 28V, 5V_ANA
    m = re.search(r"(?<![0-9.])(\d{1,2}(?:\.\d+)?)V(?![A-Za-z0-9]*\d)", n, re.I)
    if m:
        v = float(m.group(1)) * sign
        return Suggestion(net, v, _dom(v), "high", f"'{m.group(0)}' reads as {abs(v):g} V" + (f"; {sg}" if sg else ""))
    # V12, V28, V5 (voltage after V prefix)
    m = re.match(r"^[+-]?V(\d{1,2})(N?)(?:[_\W]|$)", n, re.I)
    if m:
        if m.group(2).upper() == "N":
            sign, sg = -1.0, "negative rail (trailing N)"
        v = float(m.group(1)) * sign
        return Suggestion(net, v, _dom(v), "medium", f"'{m.group(0).strip('_')}' - number after V read as volts (check)" + (f"; {sg}" if sg else ""))
    for rx, why in HINTS:
        if rx.search(n):
            return Suggestion(net, None, n, "none", f"name looks like a supply ({why}) but has no voltage number - voltage is NOT guessed; define it")
    return None


def _dom(v: float) -> str:
    s = f"{abs(v):g}".replace(".", "V")
    if "V" not in s:
        s += "V"
    return ("N" if v < 0 else "") + s


def suggest_rails(nets: Iterable[str], existing: Optional[RailMap] = None) -> List[Suggestion]:
    out = []
    for n in sorted(set(nets)):
        if existing is not None and existing.match(n) is not None:
            continue
        s = suggest_net(n)
        if s:
            out.append(s)
    return out
