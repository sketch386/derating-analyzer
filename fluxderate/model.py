"""Plain data classes shared by every module (no GUI imports anywhere in this package except gui/)."""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

GROUND_RE = re.compile(r"^(?:[ADPCS]?GND\w*|GROUND|VSS\w*|0V|COM|RTN|GND_?\w*|\w*_GND|\w*GND)$", re.I)


def is_ground_name(net: str) -> bool:
    n = net.strip().lstrip("+-")
    if not n:
        return False
    return bool(GROUND_RE.match(n)) or n.upper() in ("AGND", "DGND", "PGND", "GND", "VSS", "0V", "0")


@dataclass
class PinRef:
    net: str
    refdes: str
    pin: str
    pin_name: str = ""


@dataclass
class Netlist:
    """components: refdes -> {'footprint','comment','pins': {pin: (net, pin_name)}}; nets: net -> [PinRef]"""
    components: Dict[str, dict] = field(default_factory=dict)
    nets: Dict[str, List[PinRef]] = field(default_factory=dict)
    source: str = ""
    format: str = ""

    def add_pin(self, net: str, refdes: str, pin: str, pin_name: str = "") -> None:
        pr = PinRef(net, refdes, pin, pin_name)
        self.nets.setdefault(net, []).append(pr)
        c = self.components.setdefault(refdes, {"footprint": "", "comment": "", "pins": {}})
        c["pins"][pin] = (net, pin_name)

    def pins_of(self, refdes: str) -> List[PinRef]:
        out = []
        for pin, (net, name) in self.components.get(refdes, {}).get("pins", {}).items():
            out.append(PinRef(net, refdes, pin, name))
        return out

    def nets_of(self, refdes: str) -> List[str]:
        seen, out = set(), []
        for p in self.pins_of(refdes):
            if p.net not in seen:
                seen.add(p.net)
                out.append(p.net)
        return out

    def merge_pin_names(self, names: Dict[Tuple[str, str], str]) -> int:
        """names: (refdes, pin) -> pin name. Returns number applied."""
        n = 0
        for (rd, pin), nm in names.items():
            c = self.components.get(rd)
            if c and pin in c["pins"]:
                net, _ = c["pins"][pin]
                c["pins"][pin] = (net, nm)
                for pr in self.nets.get(net, []):
                    if pr.refdes == rd and pr.pin == pin:
                        pr.pin_name = nm
                n += 1
        return n


@dataclass
class BomLine:
    """One BOM row (may cover several reference designators)."""
    line_no: int = 0
    refdes: List[str] = field(default_factory=list)
    quantity: int = 1
    value: str = ""
    mpn: str = ""
    mpn_source: str = ""          # which column the MPN came from
    mpn_guessed: bool = False     # extracted from free text (Comment/Description)
    manufacturer: str = ""
    description: str = ""
    comment: str = ""
    type: str = ""
    package: str = ""
    rated_voltage: Optional[float] = None
    rated_power: Optional[float] = None
    rated_current: Optional[float] = None
    max_temp: Optional[float] = None
    extra: Dict[str, str] = field(default_factory=dict)


@dataclass
class Component:
    """One reference designator, merged from netlist + BOM."""
    refdes: str
    value: str = ""
    mpn: str = ""
    manufacturer: str = ""
    description: str = ""
    type: str = ""            # user/BOM type text
    category: str = ""        # classified: resistor, capacitor, inductor, diode, transistor, ic, connector, ...
    package: str = ""
    footprint: str = ""
    rated_voltage: Optional[float] = None
    rated_power: Optional[float] = None
    rated_current: Optional[float] = None
    max_temp: Optional[float] = None
    bom_line: int = 0
