"""FMEA skeleton generator (GUI-free). Consumes the parser + tracer outputs (no duplicated parsing) and the derating results.
DRAFT generator - the engineer reviews and refines; not a final signed FMEA. Connectivity can be traced but
severity/system consequence need engineer judgment."""
from __future__ import annotations
import copy, hashlib, json, os, re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
from ..model import Component
from ..partsdb.resolver import ParamResolver
from ..tracer.topology import Topology
from .derating_engine import DerateRow

DEFAULTS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "fmea_defaults.json")
INFERRED = "inferred from topology - engineer to confirm"
DISCLAIMER = ("DRAFT generator - the engineer reviews and refines; not a final signed FMEA. "
              "Connectivity can be traced but severity/system consequence need engineer judgment.")
EDITABLE = ["failure_mode", "cause", "local_effect", "downstream_effect", "S", "O", "D", "action", "reviewed", "notes", "function"]


class FmeaDefaults:
    def __init__(self, path: str = DEFAULTS_PATH):
        raw = open(path, "rb").read()
        self.data = json.loads(raw.decode("utf-8"))
        self.file_hash = hashlib.sha256(raw).hexdigest()
        self.path = path

    def mode(self, mid: str) -> dict:
        return self.data["modes"].get(mid) or self.data["modes"]["manual.generic"]


@dataclass
class FmeaRow:
    key: str
    item: str
    function: str
    mode_id: str
    failure_mode: str
    cause: str = ""
    local_effect: str = ""
    downstream_effect: str = ""
    affected_nets: List[str] = field(default_factory=list)
    affected_comps: List[str] = field(default_factory=list)
    S: int = 5
    O: int = 3
    D: int = 5
    action: str = ""
    reviewed: bool = False
    notes: str = ""
    rationale: str = ""
    source: str = "auto"                 # auto | manual
    edited: List[str] = field(default_factory=list)
    flag: str = ""                       # NEW | ''
    safety_critical: bool = False
    defaults: Dict[str, int] = field(default_factory=dict)

    @property
    def rpn(self) -> int:
        return int(self.S) * int(self.O) * int(self.D)

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in ("key", "item", "function", "mode_id", "failure_mode", "cause", "local_effect", "downstream_effect",
                                             "S", "O", "D", "action", "reviewed", "notes", "rationale", "source", "flag", "safety_critical")}
        d["rpn"] = self.rpn
        d["affected_nets"] = ", ".join(self.affected_nets)
        d["affected_comps"] = ", ".join(self.affected_comps)
        d["edited_fields"] = ", ".join(self.edited)
        return d


@dataclass
class FmeaResult:
    rows: List[FmeaRow]
    new_keys: List[str] = field(default_factory=list)
    removed_keys: List[str] = field(default_factory=list)
    deleted_keys: List[str] = field(default_factory=list)
    thresholds: Dict[str, int] = field(default_factory=dict)

    def counts(self) -> dict:
        t = self.thresholds
        c = {"rows": len(self.rows), "reviewed": sum(1 for r in self.rows if r.reviewed), "red": 0, "yellow": 0, "green": 0, "sev_flag": 0}
        for r in self.rows:
            c[color_of(r, t)] += 1
            if r.S >= t.get("sev_flag", 9): c["sev_flag"] += 1
        c["unreviewed"] = c["rows"] - c["reviewed"]
        c["new"] = len(self.new_keys); c["removed"] = len(self.removed_keys)
        return c


def color_of(r: FmeaRow, th: Dict[str, int]) -> str:
    if r.S >= th.get("sev_flag", 9) or r.rpn >= th.get("red", 200):
        return "red"
    if r.rpn >= th.get("yellow", 100):
        return "yellow"
    return "green"


def _clamp(x) -> int:
    return max(1, min(10, int(round(x))))


class FmeaGenerator:
    def __init__(self, comps: Dict[str, Component], topo: Topology, resolver: ParamResolver, derate_rows: Optional[List[DerateRow]] = None,
                 defaults: Optional[FmeaDefaults] = None, block: Optional[dict] = None, class1: bool = True):
        self.comps, self.t, self.res = comps, topo, resolver
        self.dflt = defaults or FmeaDefaults()
        self.block = block if block is not None else {}
        self.class1 = class1 and self.block.get("flight_class1_weighting", True)
        self.rows: List[FmeaRow] = []
        self.derate_worst: Dict[str, DerateRow] = {}
        for r in derate_rows or []:
            if r.status in ("FAIL", "WARN"):
                cur = self.derate_worst.get(r.refdes)
                if cur is None or (r.status == "FAIL" and cur.status != "FAIL") or (r.status == cur.status and (r.margin or 0) < (cur.margin or 0)):
                    self.derate_worst[r.refdes] = r
        sc = self.block.get("safety_critical", {})
        self.sc_nets, self.sc_parts = set(sc.get("nets", [])), set(sc.get("parts", []))

    # ---------------------------------------------------------------- text helpers
    def _label(self, rd: str) -> str:
        c = self.comps.get(rd)
        k = self.t.kind.get(rd, "")
        d = k or (c.category if c else "")
        return f"{rd} ({d}{', ' + c.mpn if c and c.mpn else ''})"

    def _v(self, net: str) -> str:
        nv = self.t.netv.get(net)
        if nv and nv.nominal is not None:
            return f"{nv.nominal:g} V"
        p = self.t.proposals.get(net)
        if p and p.voltage is not None:
            return f"~{p.voltage:g} V (inferred)"
        return "unknown V"

    def _chain(self, net: str, what: str = "collapses") -> Tuple[str, List[str], List[str]]:
        steps = self.t.downstream(net)
        comps = [n for k, n, v in steps if k == "component"]
        nets = [net] + [n for k, n, v in steps if k == "net"]
        if not steps:
            return f"net '{net}' ({self._v(net)}) {what}; no dependent supply/reference path found in the netlist", comps, nets
        parts = []
        for k, n, via in steps:
            parts.append(f"{self._label(n)} {via}" if k == "component" else f"net '{n}' {via} {what}")
        txt = f"net '{net}' ({self._v(net)}) {what} -> " + "; ".join(parts)
        return txt, comps, nets

    def _overvolt(self, net: str, v_fault: Optional[float]) -> Tuple[str, List[str], List[str]]:
        cons = [rd for rd, _p in self.t.consumers(net)]
        txt_parts, hit = [], []
        for rd in cons:
            c = self.comps.get(rd)
            rating = self.res.get(c, "Vcc_max") if c else None
            if v_fault is not None and rating is not None:
                if v_fault > rating.value:
                    txt_parts.append(f"{self._label(rd)} sees {v_fault:g} V > Vcc_max {rating.value:g} V ({rating.label()}) -> likely damaged"); hit.append(rd)
                else:
                    txt_parts.append(f"{self._label(rd)} sees {v_fault:g} V <= Vcc_max {rating.value:g} V")
            else:
                txt_parts.append(f"{self._label(rd)} supply rating unknown" if v_fault is not None else f"{self._label(rd)} exposed")
        pre = f"net '{net}' rises to {('~%g V' % v_fault) if v_fault is not None else 'an unknown higher voltage'}"
        chain = self.t.downstream(net)
        nets = [net] + [n for k, n, _v in chain if k == "net"]
        comps = list(dict.fromkeys(cons + [n for k, n, _v in chain if k == "component"]))
        return pre + (" -> " + "; ".join(txt_parts) if txt_parts else " (no supply-pin consumers identified)"), comps, nets

    def _sys(self, text: str) -> str:
        return f"{text}  [{INFERRED}]" if text else ""

    # ---------------------------------------------------------------- row creation
    def _add(self, key: str, item: str, function: str, mid: str, mode: str = "", cause: str = "", local: str = "", down: str = "",
             nets: Optional[List[str]] = None, comps: Optional[List[str]] = None, O_bump: int = 0, extra_cause: str = "", sev_nets: Optional[List[str]] = None):
        d = self.dflt.mode(mid)
        S, O, D = d["S"], d["O"], d["D"]
        rationale = f"default S/O/D {S}/{O}/{D} for '{mid}': {d['rationale']}"
        row = FmeaRow(key, item, function, mid, mode or d["name"], (cause or d["cause"]) + (("; " + extra_cause) if extra_cause else ""), local, self._sys(down) if down else "",
                      list(dict.fromkeys(nets or [])), list(dict.fromkeys(comps or [])))
        affected = set(row.affected_nets) | set(row.affected_comps) | {item}
        sc = bool(affected & (self.sc_nets | self.sc_parts))
        if sc:
            bump = self.dflt.data.get("safety_critical_bump", 2)
            S = S + bump
            rationale += f"; +{bump} severity: safety-critical item/net in the effect path ({', '.join(sorted(affected & (self.sc_nets | self.sc_parts)))})"
        elif self.class1 and (row.affected_comps or len(row.affected_nets) > 1):
            bump = self.dflt.data.get("class1_severity_bump", 1)
            S = S + bump
            rationale += f"; +{bump} severity: Class 1 flight weighting (effect propagates to other parts/nets)"
        if O_bump:
            O += O_bump
            rationale += f"; +{O_bump} occurrence: derating result for {item} is over/near its limit"
        row.S, row.O, row.D = _clamp(S), _clamp(O), _clamp(D)
        row.defaults = {"S": row.S, "O": row.O, "D": row.D}
        row.rationale = rationale
        row.safety_critical = sc
        self.rows.append(row)
        return row

    # ---------------------------------------------------------------- generation
    def generate_auto(self) -> List[FmeaRow]:
        self.rows = []
        t = self.t
        for rd in sorted(self.comps, key=_natkey):
            c = self.comps[rd]
            if rd not in t.nl.components or c.category in ("testpoint", "mechanical"):
                continue
            getattr(self, "_g_" + c.category, self._g_generic)(c)
            self._g_overstress(c)
        # rails
        for net, nv in sorted(t.netv.items()):
            if nv.kind == "rail" and not t.is_ground(net):
                self._g_rail(net)
        for net, p in sorted(t.proposals.items()):
            if net not in t.netv and p.voltage is not None:
                self._g_rail(net)
        return self.rows

    def _function_cap(self, c: Component) -> str:
        tp = self.t.two_pin_nets(c.refdes)
        if tp:
            a, b = tp
            for x, y in ((a, b), (b, a)):
                if self.t.is_ground(y) and not self.t.is_ground(x):
                    return f"capacitor on net '{x}' to ground (decoupling/bulk, {self._v(x)})"
            return f"capacitor between '{a}' and '{b}'"
        return "capacitor"

    def _g_capacitor(self, c):
        tp = self.t.two_pin_nets(c.refdes)
        fn = self._function_cap(c)
        if tp:
            a, b = tp
            rail = next((x for x, y in ((a, b), (b, a)) if self.t.is_ground(y) and not self.t.is_ground(x)), None)
            if rail:
                txt, comps, nets = self._chain(rail)
                self._add(f"{c.refdes}|capacitor.short|{rail}", c.refdes, fn, "capacitor.short", local=f"net '{rail}' shorted to ground through {c.refdes}", down=txt, nets=nets, comps=comps)
                self._add(f"{c.refdes}|capacitor.open|{rail}", c.refdes, fn, "capacitor.open", local=f"loss of local decoupling/bulk capacitance on '{rail}'",
                          down=f"higher ripple/noise and weaker transient response on net '{rail}' for: " + (", ".join(self._label(r) for r, _p in self.t.consumers(rail)) or "its loads"),
                          nets=[rail], comps=[r for r, _p in self.t.consumers(rail)])
            else:
                self._add(f"{c.refdes}|capacitor.short|{a}/{b}", c.refdes, fn, "capacitor.short", local=f"nets '{a}' and '{b}' shorted together", down=f"signals/rails on '{a}' and '{b}' tied together", nets=[a, b])
                self._add(f"{c.refdes}|capacitor.open|{a}/{b}", c.refdes, fn, "capacitor.open", local=f"loss of coupling/filter/bootstrap capacitance between '{a}' and '{b}'", nets=[a, b])
        self._add(f"{c.refdes}|capacitor.drift|", c.refdes, fn, "capacitor.drift", local="capacitance/ESR out of tolerance")

    def _resistor_role(self, rd: str):
        for reg, ri in self.t.regs.items():
            if ri.divider:
                if ri.divider["top"] == rd: return "fb_top", reg, ri
                if ri.divider["bottom"] == rd: return "fb_bottom", reg, ri
        tp = self.t.two_pin_nets(rd)
        if tp:
            for sig in tp:
                if any(r == rd for _rail, r in self.t.pullups.get(sig, [])):
                    return "pullup", sig, None
            if self.t.groups.get(tp[0]) == self.t.groups.get(tp[1]) and tp[0] != tp[1]:
                return "series", "", None
        return "other", "", None

    def _g_resistor(self, c):
        role, ref, ri = self._resistor_role(c.refdes)
        tp = self.t.two_pin_nets(c.refdes) or ("?", "?")
        a, b = tp
        if role in ("fb_top", "fb_bottom"):
            vn = ri.divider["vout_net"]
            fn = f"feedback divider {'top' if role == 'fb_top' else 'bottom'} resistor of {self._label(ref)} setting '{vn}'"
            vin = max([self.t.netv[n].hi for n in ri.vin if n in self.t.netv and self.t.netv[n].hi is not None] or [None]) if ri.vin else None
            if role == "fb_top":
                t_open, comps_o, nets_o = self._overvolt(vn, vin)
                lo_t, comps_s, nets_s = self._chain(vn, "regulates down to ~Vref")
                self._add(f"{c.refdes}|resistor.open|{a}/{b}", c.refdes, fn, "resistor.open", local=f"FB pin of {ref} pulled to ground -> regulator drives output high",
                          down=t_open, nets=nets_o, comps=comps_o)
                self._add(f"{c.refdes}|resistor.short|{a}/{b}", c.refdes, fn, "resistor.short", local=f"FB tied to output -> {ref} regulates '{vn}' down to ~Vref", down=lo_t, nets=nets_s, comps=comps_s)
            else:
                t_open, comps_o, nets_o = self.__chain_low(vn, ref)
                t_short, comps_s, nets_s = self._overvolt(vn, vin)
                self._add(f"{c.refdes}|resistor.open|{a}/{b}", c.refdes, fn, "resistor.open", local=f"FB node floats high (=Vout) -> {ref} regulates '{vn}' down to ~Vref", down=t_open, nets=nets_o, comps=comps_o)
                self._add(f"{c.refdes}|resistor.short|{a}/{b}", c.refdes, fn, "resistor.short", local=f"FB pulled to ground -> {ref} drives output high", down=t_short, nets=nets_s, comps=comps_s)
            self._add(f"{c.refdes}|resistor.drift|", c.refdes, fn, "resistor.drift", local=f"output voltage of '{vn}' shifts with divider ratio error",
                      down=f"rail '{vn}' voltage error affects: " + ", ".join(self._label(r) for r, _p in self.t.consumers(vn)), nets=[vn], comps=[r for r, _p in self.t.consumers(vn)])
            return
        if role == "pullup":
            sig = ref
            fn = f"pull-up/pull-down resistor on net '{sig}'"
            loads = [self._label(p.refdes) for p in self.t.net_pins(sig) if p.refdes != c.refdes and self.comps.get(p.refdes) and self.comps[p.refdes].category in ("ic", "transistor")]
            self._add(f"{c.refdes}|resistor.open|{a}/{b}", c.refdes, fn, "resistor.open", local=f"net '{sig}' loses its bias (floats)", down=("inputs on '%s' undefined: %s" % (sig, ", ".join(loads))) if loads else "", nets=[sig])
            self._add(f"{c.refdes}|resistor.short|{a}/{b}", c.refdes, fn, "resistor.short", local=f"net '{sig}' tied directly to its pull rail", down=("%s forced/overdriven" % ", ".join(loads)) if loads else "", nets=[sig])
        elif role == "series":
            fn = f"series resistor between '{a}' and '{b}'"
            far = [self._label(p.refdes) for n in (b,) for p in self.t.net_pins(n) if p.refdes != c.refdes and self.comps.get(p.refdes) and self.comps[p.refdes].category in ("ic", "transistor", "connector")]
            self._add(f"{c.refdes}|resistor.open|{a}/{b}", c.refdes, fn, "resistor.open", local=f"signal path '{a}' -> '{b}' interrupted (what loses bias/signal: {b})",
                      down=("receivers/loads on '%s' lose the signal: %s" % (b, ", ".join(far))) if far else "", nets=[a, b])
            self._add(f"{c.refdes}|resistor.short|{a}/{b}", c.refdes, fn, "resistor.short", local=f"series impedance lost (nets '{a}', '{b}' merge)", down="loss of current limiting / filtering" if far else "", nets=[a, b])
        else:
            fn = f"resistor between '{a}' and '{b}'"
            self._add(f"{c.refdes}|resistor.open|{a}/{b}", c.refdes, fn, "resistor.open", local=f"current path between '{a}' and '{b}' interrupted", nets=[a, b])
            self._add(f"{c.refdes}|resistor.short|{a}/{b}", c.refdes, fn, "resistor.short", local=f"'{a}' and '{b}' tied together", nets=[a, b])
        self._add(f"{c.refdes}|resistor.drift|", c.refdes, fn, "resistor.drift", local="resistance out of tolerance")

    def __chain_low(self, vn, reg):
        return self._chain(vn, "regulates down to ~Vref")

    def _g_inductor(self, c):
        rd = c.refdes
        reg = next((r for r, ri in self.t.regs.items() if ri.inductor == rd), None)
        tp = self.t.two_pin_nets(rd) or ("?", "?")
        if reg:
            vn = self.t.regs[reg].vout[0]
            txt, comps, nets = self._chain(vn)
            fn = f"output inductor of {self._label(reg)} feeding '{vn}'"
            self._add(f"{rd}|inductor.open|{tp[0]}/{tp[1]}", rd, fn, "inductor.open", local=f"no energy path from the switch node to '{vn}'", down=txt, nets=nets, comps=comps)
            self._add(f"{rd}|inductor.short|{tp[0]}/{tp[1]}", rd, fn, "inductor.short", local=f"switch node tied to output / saturation -> overcurrent in {reg} FETs",
                      down=self._overvolt(vn, max([self.t.netv[n].hi for n in self.t.regs[reg].vin if n in self.t.netv and self.t.netv[n].hi is not None] or [None]))[0],
                      nets=[vn], comps=[r for r, _p in self.t.consumers(vn)])
        else:
            fn = f"inductor between '{tp[0]}' and '{tp[1]}'"
            self._add(f"{rd}|inductor.open|{tp[0]}/{tp[1]}", rd, fn, "inductor.open", local="series path opened", nets=list(tp))
            self._add(f"{rd}|inductor.short|{tp[0]}/{tp[1]}", rd, fn, "inductor.short", local="series impedance lost", nets=list(tp))

    def _g_ferrite(self, c):
        tp = self.t.two_pin_nets(c.refdes) or ("?", "?")
        fn = f"ferrite bead between '{tp[0]}' and '{tp[1]}'"
        far = [r for r, _p in self.t.consumers(tp[1])]
        self._add(f"{c.refdes}|ferrite.open|{tp[0]}/{tp[1]}", c.refdes, fn, "ferrite.open", local=f"net '{tp[1]}' isolated from '{tp[0]}'",
                  down=("loads lose supply: %s" % ", ".join(self._label(r) for r in far)) if far else "", nets=list(tp), comps=far)
        self._add(f"{c.refdes}|ferrite.short|{tp[0]}/{tp[1]}", c.refdes, fn, "ferrite.short", local="filtering lost", nets=list(tp))

    def _g_diode(self, c):
        rd = c.refdes
        pins = self.t.nl.pins_of(rd)
        names = {p.pin_name.upper(): p for p in pins if p.pin_name}
        an, ca = names.get("A") or names.get("ANODE"), names.get("K") or names.get("C") or names.get("CATHODE")
        nets = [p.net for p in pins]
        reg = None
        if ca and an and self.t.is_ground(an.net):
            reg = next((r for r, ri in self.t.regs.items() if ca.net in ri.sw), None)
        if reg:
            ri = self.t.regs[reg]; vn = ri.vout[0] if ri.vout else ""
            fn = f"freewheel/catch diode of {self._label(reg)} (switch node '{ca.net}' to ground)"
            txt, comps, nn = self._chain(vn) if vn else ("", [], [])
            self._add(f"{rd}|diode.short|{'/'.join(nets)}", rd, fn, "diode.short", local=f"switch node '{ca.net}' shorted to ground -> {reg} high-side FET sees a short, input rail overloaded",
                      down="input net(s) %s overloaded; " % ", ".join(ri.vin) + txt, nets=ri.vin + nn, comps=comps)
            self._add(f"{rd}|diode.open|{'/'.join(nets)}", rd, fn, "diode.open", local=f"no freewheel path -> switch-node overshoot and FET stress in {reg}", down=txt, nets=nn, comps=comps)
        else:
            fn = f"diode between {' / '.join(nets)}"
            self._add(f"{rd}|diode.short|{'/'.join(nets)}", rd, fn, "diode.short", local="anode and cathode nets tied together", nets=nets)
            self._add(f"{rd}|diode.open|{'/'.join(nets)}", rd, fn, "diode.open", local="conduction path lost", nets=nets)
        self._add(f"{rd}|diode.drift|", rd, f"diode between {' / '.join(nets)}", "diode.drift", local="Vf/leakage out of tolerance")

    def _g_led(self, c):
        nets = self.t.nl.nets_of(c.refdes)
        self._add(f"{c.refdes}|led.open|", c.refdes, "indicator LED", "led.open", local="LED dark", nets=nets)
        self._add(f"{c.refdes}|led.short|", c.refdes, "indicator LED", "led.short", local="LED dark / series resistor stressed", nets=nets)

    def _g_transistor(self, c):
        rd = c.refdes
        pins = self.t.nl.pins_of(rd)
        names = {p.pin_name.upper(): p for p in pins if p.pin_name}
        d = names.get("D") or names.get("DRAIN") or names.get("C")
        s = names.get("S") or names.get("SOURCE") or names.get("E")
        g = names.get("G") or names.get("GATE") or names.get("B")
        fn = f"switch transistor ({self.t.nl.components[rd]['footprint'] or c.value})"
        if d and s:
            loads = [self._label(p.refdes) for p in self.t.net_pins(d.net) if p.refdes != rd]
            fn = f"switch: '{d.net}' to '{s.net}'" + (f", loads on '{d.net}': {', '.join(loads)}" if loads else "")
            self._add(f"{rd}|transistor.short_ds|{d.net}/{s.net}", rd, fn, "transistor.short_ds", local=f"net '{d.net}' permanently tied to '{s.net}' (switch stuck on)",
                      down=(f"load stays energised: {', '.join(loads)} ({self._v(d.net)} source)"), nets=[d.net, s.net], comps=[p.refdes for p in self.t.net_pins(d.net) if p.refdes != rd])
            self._add(f"{rd}|transistor.open|{d.net}/{s.net}", rd, fn, "transistor.open", local=f"switch never conducts: net '{d.net}' stays high / load never energised",
                      down=f"function controlled via {rd} unavailable: {', '.join(loads)}", nets=[d.net], comps=[p.refdes for p in self.t.net_pins(d.net) if p.refdes != rd])
        if g and s:
            drivers = [self._label(p.refdes) for p in self.t.net_pins(g.net) if p.refdes != rd and self.comps.get(p.refdes) and self.comps[p.refdes].category == "ic"]
            self._add(f"{rd}|transistor.gate_short|{g.net}/{s.net}", rd, fn, "transistor.gate_short", local=f"gate net '{g.net}' pulled to '{s.net}'; driver loaded",
                      down=("drivers on '%s' overloaded: %s" % (g.net, ", ".join(drivers))) if drivers else "", nets=[g.net, s.net], comps=[p.refdes for p in self.t.net_pins(g.net) if p.refdes != rd])
        self._add(f"{rd}|transistor.drift|", rd, fn, "transistor.drift", local="Vth/Rds_on shift")
        self._add(f"{rd}|transistor.thermal_runaway|", rd, fn, "transistor.thermal_runaway", local="dissipation rises with temperature - thermal runaway / destruction")

    def _g_ic(self, c):
        rd = c.refdes
        t = self.t
        kind = t.kind.get(rd, "")
        fn = f"{kind or 'IC'} {c.mpn or c.value}: {c.description}".strip()
        pos, neg = t.supplies.get(rd, ([], []))
        if rd in t.regs:
            self._g_regulator(c)
        else:
            for n in pos:
                txt, comps, nets = self._chain(n)
                self._add(f"{rd}|ic.supply_short_gnd|{n}", rd, fn, "ic.supply_short_gnd", local=f"supply net '{n}' ({self._v(n)}) pulled to ground at {rd}", down=txt, nets=nets, comps=comps + [rd])
                self._add(f"{rd}|ic.supply_open|{n}", rd, fn, "ic.supply_open", local=f"{rd} loses supply '{n}'",
                          down=self._chain_of_part(rd), nets=[n] + t.produced_nets(rd), comps=[rd])
        sig = []
        for p in t.nl.pins_of(rd):
            if t.role(rd, p.pin) not in ("supply_pos", "supply_neg", "gnd", "vout", "sw", "boot") and not t.is_ground(p.net) and p.net not in pos:
                sig.append(p.net)
        sig = list(dict.fromkeys(sig))
        if sig:
            others = [r for n in sig for r in [p.refdes for p in t.net_pins(n)] if r != rd]
            self._add(f"{rd}|ic.pin_open|", rd, fn, "ic.pin_open", local="signal pin(s) open: " + ", ".join(sig),
                      down=("signal lost for: %s" % ", ".join(self._label(r) for r in dict.fromkeys(others))) if others else "", nets=sig, comps=list(dict.fromkeys(others)))
            self._add(f"{rd}|ic.pin_short|", rd, fn, "ic.pin_short", local="signal pin(s) shorted to GND / rail / neighbouring pin: " + ", ".join(sig),
                      down=("drivers/receivers on the same nets stressed: %s" % ", ".join(self._label(r) for r in dict.fromkeys(others))) if others else "", nets=sig, comps=list(dict.fromkeys(others)))
        if kind == "opamp":
            outs = [p.net for p in t.pins_with_role(rd, "out")]
            for o in outs:
                grp = t.group_members.get(t.groups.get(o, o), [o])
                recv = [self._label(p.refdes) for n in grp for p in t.net_pins(n) if t.role(p.refdes, p.pin) == "ainput"]
                nv = t.netv.get(o)
                rng = f"{nv.lo:g}..{nv.hi:g} V" if nv else "rail"
                self._add(f"{rd}|opamp.output_saturated|{o}", rd, fn, "opamp.output_saturated", local=f"output '{o}' stuck at a supply rail ({rng})",
                          down=("downstream analog stage receives full-scale rail voltage: " + ", ".join(recv)) if recv else "", nets=grp, comps=[p.refdes for n in grp for p in t.net_pins(n) if t.role(p.refdes, p.pin) == "ainput"])
            for p in t.pins_with_role(rd, "in_p", "in_n"):
                self._add(f"{rd}|opamp.input_open|{p.net}", rd, fn, "opamp.input_open", local=f"input '{p.net}' open/floating", down="amplifier output drifts to a rail", nets=[p.net] + outs)
        self._add(f"{rd}|ic.drift|", rd, fn, "ic.drift", local="offset/gain/threshold out of tolerance")

    def _chain_of_part(self, rd: str) -> str:
        outs = self.t.produced_nets(rd)
        if not outs:
            return f"{self._label(rd)} functionality lost (connected signals invalid)"
        parts = []
        for o in outs:
            parts.append(self._chain(o)[0])
        return "; ".join(parts)

    def _g_regulator(self, c):
        rd = c.refdes
        ri = self.t.regs[rd]
        fn = f"{ri.kind} {c.mpn or c.value}: " + (f"{', '.join(ri.vin)} ({self._v(ri.vin[0])}) -> {', '.join(ri.vout)}" if ri.vin and ri.vout else "pin roles unresolved")
        vin = max([self.t.netv[n].hi for n in ri.vin if n in self.t.netv and self.t.netv[n].hi is not None] or [None])
        for vn in ri.vout:
            low, comps_l, nets_l = self._chain(vn)
            hi, comps_h, nets_h = self._overvolt(vn, vin)
            self._add(f"{rd}|regulator.stuck_low|{vn}", rd, fn, "regulator.stuck_low", local=f"{vn} output stuck low / collapsed", down=low, nets=nets_l, comps=comps_l)
            if ri.kind == "ref":
                self._add(f"{rd}|ref.drift|{vn}", rd, fn, "ref.drift", local=f"reference '{vn}' shifts", down=self._chain(vn, "is wrong")[0], nets=nets_l, comps=comps_l)
                continue
            fet = "pass element" if ri.kind in ("ldo", "load_switch") else "high-side switch"
            self._add(f"{rd}|regulator.stuck_high|{vn}", rd, fn, "regulator.stuck_high",
                      cause=f"{fet} short (input '{ri.vin[0] if ri.vin else '?'}' connects to output), feedback open",
                      local=f"output '{vn}' follows the input ({('%g V' % vin) if vin is not None else 'unknown'}) instead of regulating", down=hi, nets=nets_h, comps=comps_h)
            if ri.kind in ("buck", "boost"):
                self._add(f"{rd}|regulator.switching_failure|{vn}", rd, fn, "regulator.switching_failure", local="converter stops switching / overloads", down=low, nets=nets_l, comps=comps_l)
            self._add(f"{rd}|regulator.drift|{vn}", rd, fn, "regulator.drift", local=f"'{vn}' regulation out of tolerance",
                      down=f"supplied parts see off-nominal voltage: " + ", ".join(self._label(r) for r, _p in self.t.consumers(vn)), nets=[vn], comps=[r for r, _p in self.t.consumers(vn)])
            self._add(f"{rd}|regulator.overcurrent|{vn}", rd, fn, "regulator.overcurrent", local="current limit / foldback", down=low, nets=nets_l, comps=comps_l)
            if ri.kind == "ldo":
                self._add(f"{rd}|regulator.thermal|{vn}", rd, fn, "regulator.thermal", local="thermal shutdown / runaway", down=low, nets=nets_l, comps=comps_l)

    def _g_connector(self, c):
        rd = c.refdes
        t = self.t
        for n in t.nl.nets_of(rd):
            if t.is_ground(n):
                continue
            nv = t.netv.get(n)
            fn = f"connector {rd} pin on net '{n}'" + (" (power)" if nv and nv.kind == "rail" else " (external interface)")
            if nv is not None and nv.kind == "rail":
                txt, comps, nets = self._chain(n)
                self._add(f"{rd}|connector.pin_short|{n}", rd, fn, "connector.pin_short", local=f"'{n}' shorted to ground/adjacent pin at the connector", down=txt, nets=nets, comps=comps)
                self._add(f"{rd}|connector.pin_open|{n}", rd, fn, "connector.pin_open", local=f"'{n}' not delivered through the connector", down=txt, nets=nets, comps=comps)
            else:
                loads = [p.refdes for p in t.net_pins(n) if p.refdes != rd]
                dn = ("connected parts see a shorted/invalid signal: %s" % ", ".join(self._label(r) for r in loads)) if loads else ""
                self._add(f"{rd}|connector.pin_short|{n}", rd, fn, "connector.pin_short", local=f"external signal '{n}' shorted to ground/adjacent pin", down=dn, nets=[n], comps=loads)
                self._add(f"{rd}|connector.pin_open|{n}", rd, fn, "connector.pin_open", local=f"signal '{n}' lost at the connector", down=dn, nets=[n], comps=loads)
        self._add(f"{rd}|connector.mismate|", rd, f"connector {rd}", "connector.mismate", local="reversed/offset mate applies the wrong signals to pins",
                  down="every net on this connector sees the wrong signal; check keying", nets=[n for n in t.nl.nets_of(rd)])

    def _g_generic(self, c):
        pass

    def _g_overstress(self, c):
        r = self.derate_worst.get(c.refdes)
        if not r:
            return
        bump = self.dflt.data.get("overstress_occurrence_bump", {}).get(r.status, 0)
        ratio_txt = (f"{r.applied:g} {r.unit} applied vs {r.allowable:g} {r.unit} allowable" if r.applied is not None and r.allowable is not None else "see derating table")
        self._add(f"{c.refdes}|overstress|{r.check}", c.refdes, f"{c.category} {c.mpn or c.value}", "ic.overstress",
                  mode=f"Overstress-induced failure ({r.check})", cause=f"derating {r.status}: {r.check} {ratio_txt} ({r.standard} {r.class_id})",
                  local=f"{c.refdes} operated beyond its derated {r.check.lower()} limit - accelerated wear-out or failure short/open/drift",
                  down=self._chain_of_part(c.refdes) if c.category == "ic" else "", nets=self.t.nl.nets_of(c.refdes), comps=[c.refdes], O_bump=bump)

    def _g_rail(self, net: str):
        t = self.t
        txt, comps, nets = self._chain(net)
        fn = f"power rail '{net}' ({self._v(net)}), fed by " + (", ".join(self._label(r) for r in t.feeders(net)) or "source outside this netlist")
        self._add(f"{net}|rail.short_gnd|", net, fn, "rail.short_gnd", local=f"'{net}' pulled to ground", down=txt, nets=nets, comps=comps)
        feeders = t.feeders(net)
        vin = None
        if feeders:
            ri = t.regs[feeders[0]]
            vin = max([t.netv[n].hi for n in ri.vin if n in t.netv and t.netv[n].hi is not None] or [None])
        ov, comps_o, nets_o = self._overvolt(net, vin)
        self._add(f"{net}|rail.overvoltage|", net, fn, "rail.overvoltage", local=f"'{net}' above nominal", down=ov, nets=nets_o, comps=comps_o)
        self._add(f"{net}|rail.undervoltage|", net, fn, "rail.undervoltage", local=f"'{net}' below minimum operating voltage", down=txt, nets=nets, comps=comps)

    # ---------------------------------------------------------------- merge with project edits
    def build(self) -> FmeaResult:
        blk = self.block
        blk.setdefault("edits", {}); blk.setdefault("manual_rows", []); blk.setdefault("deleted", [])
        blk.setdefault("merged", {}); blk.setdefault("last_keys", [])
        blk.setdefault("thresholds", {"red": 200, "yellow": 100, "sev_flag": 9})
        auto = self.generate_auto()
        by_key = {r.key: r for r in auto}
        for m in blk["manual_rows"]:
            r = FmeaRow(m["key"], m.get("item", ""), m.get("function", ""), m.get("mode_id", "manual.generic"), m.get("failure_mode", ""),
                        m.get("cause", ""), m.get("local_effect", ""), m.get("downstream_effect", ""), S=m.get("S", 5), O=m.get("O", 3), D=m.get("D", 5),
                        action=m.get("action", ""), reviewed=m.get("reviewed", False), notes=m.get("notes", ""), rationale="manual row (engineer-entered)", source="manual")
            r.defaults = {"S": r.S, "O": r.O, "D": r.D}
            by_key[r.key] = r
        cur_keys = [k for k, r in by_key.items() if r.source == "auto"]
        last = set(blk["last_keys"])
        new = [k for k in cur_keys if last and k not in last]
        removed = [k for k in last if k not in by_key]
        deleted = set(blk["deleted"])
        merged = blk["merged"]
        rows = []
        for k, r in by_key.items():
            if k in deleted or k in merged:
                continue
            ed = blk["edits"].get(k, {})
            for f_, v in ed.items():
                if f_ in EDITABLE or f_ in ("S", "O", "D"):
                    setattr(r, f_, v); r.edited.append(f_)
            for kk, into in merged.items():
                if into == k:
                    r.notes = (r.notes + f" | merged: {by_key[kk].failure_mode} ({kk})" if kk in by_key else r.notes + f" | merged: {kk}").strip(" |")
            if k in new:
                r.flag = "NEW"
            rows.append(r)
        rows.sort(key=lambda r: (-r.rpn, -r.S, r.key))
        return FmeaResult(rows, new, removed, sorted(deleted), dict(blk["thresholds"]))

    def commit_keys(self):
        """Call after the engineer has seen the 'new rows' list so the next regenerate compares against this generation."""
        self.block["last_keys"] = [r.key for r in self.rows if r.source == "auto"]


# ---------------------------------------------------------------- edit API (persist into project block)
def edit_row(block: dict, key: str, **fields) -> None:
    ed = block.setdefault("edits", {}).setdefault(key, {})
    for k, v in fields.items():
        if k in ("S", "O", "D"):
            v = max(1, min(10, int(v)))
        ed[k] = v
    for m in block.get("manual_rows", []):
        if m["key"] == key:
            m.update({k: v for k, v in fields.items()})


def add_manual_row(block: dict, item: str, failure_mode: str, **fields) -> str:
    n = 1 + max([int(m["key"].split("-")[1]) for m in block.get("manual_rows", []) if m["key"].startswith("manual-")] or [0])
    key = f"manual-{n}"
    row = {"key": key, "item": item, "failure_mode": failure_mode, "mode_id": "manual.generic", "S": 5, "O": 3, "D": 5}
    row.update(fields)
    block.setdefault("manual_rows", []).append(row)
    return key


def delete_row(block: dict, key: str) -> None:
    if key.startswith("manual-"):
        block["manual_rows"] = [m for m in block.get("manual_rows", []) if m["key"] != key]
    else:
        if key not in block.setdefault("deleted", []):
            block["deleted"].append(key)


def restore_row(block: dict, key: str) -> None:
    block["deleted"] = [k for k in block.get("deleted", []) if k != key]
    block.get("merged", {}).pop(key, None)


def merge_rows(block: dict, key_from: str, key_into: str) -> None:
    block.setdefault("merged", {})[key_from] = key_into


def _natkey(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]
