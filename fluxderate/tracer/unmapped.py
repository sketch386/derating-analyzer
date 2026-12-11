"""Unmapped-net detection: every net on a power pin without a rail mapping is reported, never skipped."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from ..model import Component, Netlist
from ..rails.railmap import RailMap
from ..rails.suggester import suggest_net
from .topology import Topology
from .pins import is_power_role


@dataclass
class UnmappedNet:
    net: str
    pins: List[Tuple[str, str, str, str]]     # (refdes, pin, pin_name, role)
    reason: str
    inferred_voltage: Optional[float] = None
    inferred_source: str = ""
    inferred_detail: str = ""
    suggestion: str = ""
    components: List[str] = field(default_factory=list)


def power_pin_flags(topo: Topology, overrides: Optional[Dict[str, bool]] = None) -> Dict[Tuple[str, str], bool]:
    """(refdes, pin) -> is power pin. Auto from pin-name role; user override key 'U1:3' -> True/False."""
    overrides = overrides or {}
    out = {}
    for rd, pins in topo.roles.items():
        for pin, role in pins.items():
            c = topo.comps.get(rd)
            if c is None or c.category in ("resistor", "capacitor", "inductor", "ferrite", "diode", "led"):
                continue
            auto = is_power_role(role)
            out[(rd, pin)] = overrides.get(f"{rd}:{pin}", auto)
    for k, v in overrides.items():                 # overrides for pins with no role entry (e.g. connector pins)
        rd, _, pin = k.partition(":")
        out.setdefault((rd, pin), v)
    return out


def find_unmapped(topo: Topology, rails: RailMap, power_overrides: Optional[Dict[str, bool]] = None) -> List[UnmappedNet]:
    flags = power_pin_flags(topo, power_overrides)
    by_net: Dict[str, List[Tuple[str, str, str, str]]] = {}
    for (rd, pin), is_pwr in flags.items():
        if not is_pwr:
            continue
        for p in topo.nl.pins_of(rd):
            if p.pin == pin:
                by_net.setdefault(p.net, []).append((rd, pin, p.pin_name, topo.role(rd, pin)))
    out: List[UnmappedNet] = []
    for net, pins in sorted(by_net.items()):
        if topo.is_ground(net):
            continue
        if rails.voltage_of(net) is not None:
            continue
        reason = "connected to a power pin but no rail defined"
        u = UnmappedNet(net, pins, reason)
        prop = topo.proposals.get(net)
        if prop:
            u.inferred_voltage, u.inferred_source, u.inferred_detail = prop.voltage, prop.source, prop.detail
            u.reason = "voltage inferred by the tracer - confirm or define the rail"
        s = suggest_net(net)
        if s:
            u.suggestion = (f"{s.voltage:g} V ({s.confidence})" if s.voltage is not None else "name looks like a supply, no voltage guess") + f" - {s.reason}"
        u.components = sorted({p[0] for p in pins} | {p.refdes for p in topo.net_pins(net)})
        out.append(u)
    # nets that look like supplies by name but touch no known power pin (e.g. netlist without pin names)
    seen = {u.net for u in out}
    for net in sorted(topo.nl.nets):
        if net in seen or topo.is_ground(net) or rails.voltage_of(net) is not None:
            continue
        s = suggest_net(net)
        if s is None:
            continue
        touches_ic = any(topo.comps.get(p.refdes) and topo.comps[p.refdes].category == "ic" for p in topo.net_pins(net))
        numeric = s.voltage is not None and s.voltage != 0
        if (numeric and touches_ic) or (s.confidence == "none" and topo.no_pin_names and touches_ic):
            pins = [(p.refdes, p.pin, p.pin_name, topo.role(p.refdes, p.pin)) for p in topo.net_pins(net)]
            u = UnmappedNet(net, pins, "net name looks like a supply but no power pin was identified here and no rail is defined",
                            suggestion=f"{s.voltage:g} V ({s.confidence}) - {s.reason}" if s.voltage is not None else s.reason)
            prop = topo.proposals.get(net)
            if prop:
                u.inferred_voltage, u.inferred_source, u.inferred_detail = prop.voltage, prop.source, prop.detail
            u.components = sorted({p.refdes for p in topo.net_pins(net)})
            out.append(u)
    return out
