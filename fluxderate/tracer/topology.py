"""Topology-aware voltage inference: builds a graph from the netlist and traces power flow.

Key rule: a regulator OUTPUT net never inherits its INPUT net's voltage. Every net gets its own value:
  defined (rail map)  >  inferred (FB divider / part number / net-name hint / pass-through)  >  unknown.
Inferred rail values are PROPOSALS (need user confirmation; confirming adds a rail to the rail map)."""
from __future__ import annotations
import json, os, re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple
from ..model import Component, Netlist, PinRef, is_ground_name
from ..rails.railmap import Rail, RailMap
from ..rails.suggester import suggest_net
from ..units import parse_resistance
from .pins import classify_pin_name, is_power_role

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def load_families(extra: Optional[List[dict]] = None) -> List[Tuple[str, "re.Pattern", str]]:
    p = os.path.join(DATA_DIR, "part_families.json")
    fams = json.load(open(p, encoding="utf-8"))["families"]
    out = []
    for f in list(extra or []) + fams:
        out.append((f["kind"], re.compile(f["pattern"], re.I), f.get("note", "")))
    return out


@dataclass
class NetV:
    net: str
    lo: Optional[float]
    hi: Optional[float]
    kind: str                    # rail | signal | ground
    source: str                  # rail_map | fb_divider | part_number | name_hint | passthrough | ic_supply | opamp_supply | user_bounds | pullup
    confidence: str              # defined | user | high | medium | low
    basis: str                   # rail map | tracer-inferred | user-entered | external-interface-entered
    detail: str = ""
    domain: str = ""
    provisional: bool = False    # inferred rail not yet confirmed

    @property
    def nominal(self) -> Optional[float]:
        if self.lo is None or self.hi is None:
            return None
        return self.hi if abs(self.hi) >= abs(self.lo) else self.lo


@dataclass
class RegInfo:
    refdes: str
    kind: str
    kind_source: str            # part_number | pin_names
    vin: List[str] = field(default_factory=list)
    vout: List[str] = field(default_factory=list)
    sw: List[str] = field(default_factory=list)
    fb: List[str] = field(default_factory=list)
    en: List[str] = field(default_factory=list)
    inductor: str = ""
    divider: Optional[dict] = None      # {top, bottom, fb_net, vout_net}
    unresolved: List[str] = field(default_factory=list)   # what is missing ('pin roles', 'Vref', ...)


@dataclass
class Proposal:
    net: str
    voltage: Optional[float]
    source: str
    confidence: str
    detail: str
    refdes: str = ""


class Topology:
    def __init__(self, netlist: Netlist, comps: Dict[str, Component], rails: RailMap, *, families=None,
                 pin_roles: Optional[Dict[str, Dict[str, str]]] = None,
                 param_lookup: Optional[Callable[[str, str], Optional[float]]] = None,
                 net_bounds: Optional[Dict[str, dict]] = None, include_provisional: bool = False):
        self.nl, self.comps, self.rails = netlist, comps, rails
        self.families = families or load_families()
        self.pin_role_over = pin_roles or {}
        self.param = param_lookup or (lambda rd, p: None)
        self.net_bounds = net_bounds or {}
        self.include_provisional = include_provisional
        self.kind: Dict[str, str] = {}
        self.kind_source: Dict[str, str] = {}
        self.roles: Dict[str, Dict[str, str]] = {}
        self.regs: Dict[str, RegInfo] = {}
        self.netv: Dict[str, NetV] = {}
        self.proposals: Dict[str, Proposal] = {}
        self.groups: Dict[str, str] = {}            # net -> group representative (series-traced signal group)
        self.group_members: Dict[str, List[str]] = {}
        self.pullups: Dict[str, List[Tuple[str, str]]] = {}   # signal net -> [(rail net, resistor refdes)]
        self.supplies: Dict[str, Tuple[List[str], List[str]]] = {}  # IC -> (pos nets, neg nets)
        self.notes: Dict[str, List[str]] = {}       # net -> notes
        self.unresolved_ics: List[Tuple[str, str]] = []   # (refdes, what is needed)
        self.no_pin_names = not any(pr.pin_name for prs in self.nl.nets.values() for pr in prs)
        self._build()

    # ------------------------------------------------------------------ helpers
    def _note(self, net: str, text: str):
        self.notes.setdefault(net, []).append(text)

    def is_ground(self, net: str) -> bool:
        r = self.rails.match(net)
        if r is not None and r.voltage == 0.0 and r.vmin is None and r.vmax is None:
            return True
        if r is not None and r.voltage is not None and r.voltage != 0.0:
            return False
        return is_ground_name(net)

    def net_pins(self, net: str) -> List[PinRef]:
        return self.nl.nets.get(net, [])

    def comp_kind(self, rd: str) -> str:
        return self.kind.get(rd, "")

    def role(self, rd: str, pin: str) -> str:
        return self.roles.get(rd, {}).get(pin, "other")

    def pins_with_role(self, rd: str, *roles: str) -> List[PinRef]:
        return [p for p in self.nl.pins_of(rd) if self.role(rd, p.pin) in roles]

    def two_pin_nets(self, rd: str) -> Optional[Tuple[str, str]]:
        nets = [p.net for p in self.nl.pins_of(rd)]
        if len(nets) == 2:
            return nets[0], nets[1]
        return None

    # ------------------------------------------------------------------ build
    def _classify_function(self, rd: str, c: Component) -> Tuple[str, str]:
        if c.category not in ("ic", "unknown", "transistor"):
            return "", ""
        if c.category == "transistor":
            return "", ""
        for text in (c.mpn, c.value, c.description):
            if not text:
                continue
            tok = text.strip()
            for kind, rx, note in self.families:
                if rx.search(tok):
                    return kind, "part_number"
        names = {re.sub(r"\d+$", "", (p.pin_name or "").upper()) for p in self.nl.pins_of(rd)}
        has = lambda *xs: any(any(x == n or n.startswith(x) for n in names) for x in xs)
        if has("SW", "LX", "PH") and has("FB", "VSENSE", "VFB") and has("VIN", "IN"):
            return "buck", "pin_names"
        if has("VIN", "IN") and has("VOUT", "OUT") and has("GND") and len([n for n in names if n]) <= 6 and not has("IN+", "IN-", "INP", "INN"):
            return "ldo", "pin_names"
        if has("IN+", "INP", "+IN") and has("IN-", "INN", "-IN") and has("OUT"):
            return "opamp", "pin_names"
        return "", ""

    def _build(self):
        # 1. functions + roles
        for rd, c in self.comps.items():
            if rd not in self.nl.components:
                continue
            k, ks = self._classify_function(rd, c)
            if k:
                self.kind[rd], self.kind_source[rd] = k, ks
            self.roles[rd] = {}
            for p in self.nl.pins_of(rd):
                ov = self.pin_role_over.get(rd, {}).get(p.pin)
                self.roles[rd][p.pin] = ov if ov else (classify_pin_name(p.pin_name, k) if c.category in ("ic", "unknown", "transistor", "connector") else "other")
        # 2. defined rails
        for net in self.nl.nets:
            r = self.rails.voltage_of(net)
            if r is not None:
                lo, hi = r.lo, r.hi
                kind = "ground" if (r.voltage == 0 and r.vmin is None and r.vmax is None) else "rail"
                self.netv[net] = NetV(net, lo, hi, kind, "rail_map", "defined", "rail map",
                                      f"rail '{r.net}' {r.domain}".strip(), r.domain or net)
            elif is_ground_name(net):
                self.netv[net] = NetV(net, 0.0, 0.0, "ground", "ground_name", "defined", "rail map", "ground net name", "GND")
        # 3. regulators (iterate: load-switch pass-through and chained refs can depend on earlier results)
        for rd, k in self.kind.items():
            if k in ("ldo", "buck", "boost", "ref", "load_switch"):
                self.regs[rd] = self._reg_info(rd, k)
        for _ in range(4):
            changed = False
            for rd, ri in self.regs.items():
                changed |= self._infer_reg(ri)
            if not changed:
                break
        # 4. supplies of ICs
        for rd, c in self.comps.items():
            if rd in self.nl.components and c.category == "ic":
                pos = [p.net for p in self.pins_with_role(rd, "supply_pos") if not self.is_ground(p.net)]
                neg = [p.net for p in self.pins_with_role(rd, "supply_neg")]
                self.supplies[rd] = (list(dict.fromkeys(pos)), list(dict.fromkeys(neg)))
        # 4b. regulator-internal nodes (switch node, feedback node)
        self._regulator_nodes()
        # 5. signal groups + ranges
        self._signal_groups()
        self._signal_ranges()

    def _is_rail_like(self, net: str) -> bool:
        nv = self.netv.get(net)
        return nv is not None and nv.kind in ("rail", "ground")

    # ---------------- regulators
    def _reg_info(self, rd: str, kind: str) -> RegInfo:
        ri = RegInfo(rd, kind, self.kind_source.get(rd, ""))
        for p in self.nl.pins_of(rd):
            r = self.role(rd, p.pin)
            if r == "supply_pos": ri.vin.append(p.net)
            elif r == "vout": ri.vout.append(p.net)
            elif r == "sw": ri.sw.append(p.net)
            elif r == "fb": ri.fb.append(p.net)
            elif r == "en": ri.en.append(p.net)
        ri.vin = list(dict.fromkeys(ri.vin)); ri.vout = list(dict.fromkeys(ri.vout))
        if kind in ("buck", "boost") and not ri.vout and ri.sw:
            for swn in ri.sw:                                  # trace SW -> inductor -> output net
                for pr in self.net_pins(swn):
                    c = self.comps.get(pr.refdes)
                    if c and c.category in ("inductor", "ferrite") :
                        tp = self.two_pin_nets(pr.refdes)
                        if tp:
                            other = tp[1] if tp[0] == swn else tp[0]
                            if other != swn and not is_ground_name(other):
                                ri.vout.append(other); ri.inductor = pr.refdes
        if not ri.vin and not ri.vout and not ri.sw:
            ri.unresolved.append("pin roles (no pin names - assign VIN/VOUT/SW/FB in Pin roles)")
            self.unresolved_ics.append((rd, "pin roles"))
        elif not ri.vout:
            ri.unresolved.append("output net (assign the VOUT role or an inductor on SW)")
            self.unresolved_ics.append((rd, "output net"))
        # FB divider
        for fbn in ri.fb:
            top = bot = None
            for pr in self.net_pins(fbn):
                c = self.comps.get(pr.refdes)
                if c and c.category == "resistor":
                    tp = self.two_pin_nets(pr.refdes)
                    if tp:
                        other = tp[1] if tp[0] == fbn else tp[0]
                        if self.is_ground(other): bot = pr.refdes
                        elif other in ri.vout: top = pr.refdes
            if top and bot:
                ri.divider = {"top": top, "bottom": bot, "fb_net": fbn, "vout_net": next(iter(ri.vout), "")}
        return ri

    def _fixed_from_part_number(self, rd: str) -> Optional[Tuple[float, str]]:
        c = self.comps[rd]
        for text in (c.mpn, c.value):
            if not text:
                continue
            m = re.search(r"[-_/](\d{1,2})(?:\.|V|P)(\d{1,2})(?:[-_/A-Za-z]|$)", text)
            if m:
                return float(f"{m.group(1)}.{m.group(2)}"), f"'{text}' contains fixed-output code {m.group(0).strip('-_/')}"
        return None

    def _infer_reg(self, ri: RegInfo) -> bool:
        changed = False
        for vn in ri.vout:
            cur = self.netv.get(vn)
            if cur is not None and not cur.provisional:
                continue                                     # defined by the user
            prop = self._propose_vout(ri, vn)
            old = self.proposals.get(vn)
            if prop is None:
                if vn not in ri.unresolved and ri.kind != "ref":
                    pass
                continue
            if old is None or (old.voltage, old.source) != (prop.voltage, prop.source):
                self.proposals[vn] = prop; changed = True
            if self.include_provisional and prop.voltage is not None:
                self.netv[vn] = NetV(vn, prop.voltage, prop.voltage, "rail", prop.source, prop.confidence, "tracer-inferred",
                                     prop.detail, vn, provisional=True)
        return changed

    def _propose_vout(self, ri: RegInfo, vn: str) -> Optional[Proposal]:
        rd = ri.refdes
        user_vout = self.param(rd, "Vout")
        if user_vout is not None:
            return Proposal(vn, user_vout, "user_part_value", "high", f"Vout={user_vout:g} V entered for {rd}", rd)
        if ri.kind == "load_switch":
            for vin in ri.vin:
                nv = self.netv.get(vin)
                if nv and nv.kind == "rail" and (not nv.provisional or self.include_provisional) and nv.hi is not None:
                    return Proposal(vn, nv.hi, "passthrough", "medium",
                                    f"load switch {rd}: output follows input net '{vin}' ({nv.hi:g} V) minus switch drop", rd)
            return None
        if ri.divider:
            d = ri.divider
            rt = parse_resistance(self.comps[d["top"]].value); rb = parse_resistance(self.comps[d["bottom"]].value)
            vref = self.param(rd, "Vref")
            if rt is not None and rb:
                if vref is not None:
                    v = vref * (1 + rt / rb)
                    return Proposal(vn, round(v, 4), "fb_divider", "medium",
                                    f"Vout = Vref*(1+{d['top']}/{d['bottom']}) = {vref:g}*(1+{rt:g}/{rb:g}) = {v:.4g} V (Vref entered by user)", rd)
                if "Vref" not in ri.unresolved:
                    ri.unresolved.append("Vref")
                    self.unresolved_ics.append((rd, "Vref"))
        fx = self._fixed_from_part_number(rd)
        if fx and not ri.divider:
            return Proposal(vn, fx[0], "part_number", "medium", fx[1], rd)
        s = suggest_net(vn)
        if s and s.voltage is not None and s.voltage != 0:
            return Proposal(vn, s.voltage, "name_hint", "low" if ri.divider else s.confidence if s.confidence != "high" else "medium",
                            f"net name: {s.reason} (regulator output net - confirm)", rd)
        return None

    def _regulator_nodes(self):
        for rd, ri in self.regs.items():
            if ri.kind == "buck":
                his = [self.netv[v].hi for v in ri.vin if v in self.netv and self.netv[v].kind == "rail" and self.netv[v].hi is not None
                       and not self.netv[v].provisional]
                for swn in ri.sw:
                    if swn not in self.netv and his:
                        self.netv[swn] = NetV(swn, 0.0, max(his), "signal", "regulator_sw", "medium", "tracer-inferred",
                                              f"switch node of buck {rd} swings 0..Vin (ringing/overshoot not included)", swn)
            if ri.divider:
                d = ri.divider
                fbn, vn = d["fb_net"], d["vout_net"]
                nv = self.netv.get(vn)
                rt = parse_resistance(self.comps[d["top"]].value); rb = parse_resistance(self.comps[d["bottom"]].value)
                if fbn not in self.netv and nv and nv.kind == "rail" and nv.hi is not None and rt is not None and rb:
                    v = nv.hi * rb / (rt + rb)
                    self.netv[fbn] = NetV(fbn, v, v, "signal", "fb_divider", "medium", "tracer-inferred",
                                          f"divider midpoint {d['top']}/{d['bottom']} from {vn}={nv.hi:g} V", fbn)

    # ---------------- signal groups
    def _signal_groups(self):
        parent: Dict[str, str] = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra
        for net in self.nl.nets:
            find(net)
        for rd, c in self.comps.items():
            if rd not in self.nl.components:
                continue
            if c.category in ("resistor", "ferrite") or (c.category == "inductor" and False):
                tp = self.two_pin_nets(rd)
                if not tp or tp[0] == tp[1]:
                    continue
                a, b = tp
                ra, rb = self._is_rail_like(a), self._is_rail_like(b)
                if c.category == "resistor" and (ra != rb) and not (self.is_ground(a) or self.is_ground(b)):
                    rail, sig = (a, b) if ra else (b, a)
                    self.pullups.setdefault(sig, []).append((rail, rd))          # pull-up / pull-down hint
                    continue
                if ra or rb or self.is_ground(a) or self.is_ground(b):
                    continue
                union(a, b)
        for net in self.nl.nets:
            r = find(net)
            self.groups[net] = r
            self.group_members.setdefault(r, []).append(net)

    def supply_range(self, rd: str) -> Optional[Tuple[float, float, str]]:
        pos, neg = self.supplies.get(rd, ([], []))
        his = []
        for n in pos:
            nv = self.netv.get(n)
            if nv and nv.kind == "rail" and nv.hi is not None:
                his.append((nv.hi, n))
        if not his:
            return None
        hi, hn = max(his)
        los = []
        for n in neg:
            nv = self.netv.get(n)
            if nv and nv.lo is not None:
                los.append(nv.lo)
        lo = min(los) if los else 0.0
        detail = f"{rd} supply {hn} ({hi:g} V)" + (f" / neg {lo:g} V" if los and lo != 0 else "")
        return lo, hi, detail

    def _signal_ranges(self):
        members = self.group_members
        for rep, nets in members.items():
            sig_nets = [n for n in nets if n not in self.netv]
            if not sig_nets:
                continue
            los, his, details, srcs = [], [], [], set()
            user = [n for n in nets if n in self.net_bounds]
            if user:
                b = self.net_bounds[user[0]]
                lo, hi = b.get("min"), b.get("max")
                if lo is not None and hi is not None:
                    for n in sig_nets:
                        bb = self.net_bounds.get(n, b)
                        basis = "external-interface-entered" if bb.get("kind") == "external" else "user-entered"
                        self.netv[n] = NetV(n, bb.get("min", lo), bb.get("max", hi), "signal", "user_bounds", "user", basis,
                                            "entered in the Inputs form", n)
                    continue
            for n in nets:
                for pr in self.net_pins(n):
                    c = self.comps.get(pr.refdes)
                    if not c or c.category not in ("ic",):
                        continue
                    k = self.kind.get(pr.refdes, "")
                    role = self.role(pr.refdes, pr.pin)
                    if k in ("level_shifter", "isolator"):
                        continue
                    if role in ("supply_pos", "supply_neg", "gnd", "ainput", "in_p", "in_n", "vref", "fb", "en", "sw", "boot", "vout"):
                        continue
                    sr = self.supply_range(pr.refdes)
                    if not sr:
                        continue
                    if k == "opamp" and role == "out":
                        srcs.add("opamp_supply")
                    else:
                        srcs.add("ic_supply")
                    los.append(sr[0]); his.append(sr[1]); details.append(sr[2])
            for n in nets:                                       # pull-up/-down resistor hints
                for rail, rd in self.pullups.get(n, []):
                    nv = self.netv.get(rail)
                    if nv and nv.kind == "rail" and nv.hi is not None and not nv.provisional:
                        los.append(min(0.0, nv.lo)); his.append(nv.hi); details.append(f"{rd} to {rail}"); srcs.add("pullup")
            if not his:
                for n in sig_nets:
                    self._note(n, "no driving IC supply found - range unknown")
                continue
            lo, hi = min(los), max(his)
            for n in sig_nets:
                src = "opamp_supply" if srcs == {"opamp_supply"} else ("pullup" if srcs == {"pullup"} else "ic_supply")
                conf = "medium" if len(set(round(x, 3) for x in his)) == 1 else "low"
                self.netv[n] = NetV(n, lo, hi, "signal", src, conf, "tracer-inferred",
                                    "; ".join(dict.fromkeys(details)) + (f" (via series trace through {len(nets)} net(s))" if len(nets) > 1 else ""), n)
                if len(set(round(x, 3) for x in his)) > 1:
                    self._note(n, "mixed supply domains on this signal net - worst case used; add a level shifter or confirm")

    # ------------------------------------------------------------------ queries used by other modules
    def net_voltage(self, net: str) -> Optional[NetV]:
        return self.netv.get(net)

    def consumers(self, net: str) -> List[Tuple[str, str]]:
        """Components with a supply pin (supply_pos / vin) on this net -> [(refdes, pin)]."""
        out = []
        for pr in self.net_pins(net):
            if self.role(pr.refdes, pr.pin) == "supply_pos":
                out.append((pr.refdes, pr.pin))
        return out

    def produced_nets(self, rd: str) -> List[str]:
        """Nets whose value is created by this component (regulator/ref/load-switch outputs, op-amp outputs)."""
        if rd in self.regs:
            return list(self.regs[rd].vout)
        if self.kind.get(rd) == "opamp":
            return [p.net for p in self.pins_with_role(rd, "out")]
        return []

    def feeders(self, net: str) -> List[str]:
        return [rd for rd in self.regs if net in self.regs[rd].vout]

    def vref_nets(self, rd: str) -> List[str]:
        return [p.net for p in self.pins_with_role(rd, "vref")]

    def is_external(self, net: str) -> bool:
        return any(self.comps.get(pr.refdes) and self.comps[pr.refdes].category == "connector" for pr in self.net_pins(net))

    def downstream(self, net: str, max_depth: int = 6) -> List[Tuple[str, str, str]]:
        """Walk power/reference dependencies from a net that loses/gets wrong voltage.
        Returns ordered list of (kind, name, via) with kind in {'component','net'}."""
        seen_n, seen = {net}, set()
        out: List[Tuple[str, str, str]] = []
        frontier = [(net, 0)]
        while frontier:
            n, depth = frontier.pop(0)
            if depth >= max_depth:
                continue
            deps = [(rd, "supply", f"supplied from {n}") for rd, _p in self.consumers(n)]
            for pr in self.net_pins(n):
                r = self.role(pr.refdes, pr.pin)
                if r == "vref":
                    deps.append((pr.refdes, "vref", f"loses its reference input (VREF pin on {n})"))
                elif r in ("en", "fb"):
                    deps.append((pr.refdes, r, f"{r.upper()} pin on {n}"))
            for rd, kind, via in deps:
                if (rd, kind) in seen:
                    continue
                seen.add((rd, kind))
                out.append(("component", rd, via))
                for on in self.produced_nets(rd):
                    if on not in seen_n:
                        seen_n.add(on)
                        out.append(("net", on, f"output of {rd}"))
                        frontier.append((on, depth + 1))
        return out
