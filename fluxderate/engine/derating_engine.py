"""Derating engine (GUI-free). Per-part, per-pin stress vs. standard-derated allowable.
Checks run only where operating voltage is known from defined rails (or tracer-derived values built on defined rails).
Anything lacking required data is NOT-CHECKED with a reason - never a silent pass."""
from __future__ import annotations
import math, re
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple
from ..model import Component, Netlist
from ..partsdb.resolver import ParamResolver, ParamValue
from ..tracer.topology import Topology, NetV
from ..units import parse_resistance
from .standards import StandardSet, allowable

STATUS_ORDER = {"FAIL": 0, "WARN": 1, "NOT-CHECKED": 2, "PASS": 3}
SKIP_CATEGORIES = {"testpoint", "mechanical"}


@dataclass
class DerateRow:
    refdes: str
    mpn: str
    part_type: str
    std_category: str
    check: str                      # human label, e.g. 'Voltage (reverse)', 'Power'
    param: str                      # engine param key: voltage|power|current|vgs|tj|temp
    net: str = ""
    pins: str = ""
    applied: Optional[float] = None
    rated: Optional[float] = None
    unit: str = ""
    ratio: Optional[float] = None   # applied / rated
    limit: Optional[float] = None   # derating factor applied
    allowable: Optional[float] = None
    margin: Optional[float] = None  # (allowable - applied) / allowable
    status: str = "NOT-CHECKED"
    reason: str = ""
    standard: str = ""
    class_id: str = ""
    factor_key: str = ""
    factor_state: str = ""          # default | overridden
    factor_detail: str = ""         # e.g. 'override 0.5 (standard 0.6)'
    source_doc: str = ""
    data_source: str = ""
    basis: str = ""                 # rail map | tracer-inferred | user-entered | external-interface-entered
    verify: str = ""
    notes: List[str] = field(default_factory=list)
    partial: bool = False
    eee_badge: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["notes"] = "; ".join(self.notes)
        return d


@dataclass
class DerateSettings:
    ambient_c: float = 25.0
    warn_fraction: float = 0.9        # WARN when applied > warn_fraction * allowable
    temp_margin_c: float = 10.0       # tool preference for the ambient-vs-rated-temperature check (not a standard value)


@dataclass
class DerateContext:
    comps: Dict[str, Component]
    topo: Topology
    resolver: ParamResolver
    std: StandardSet
    settings: DerateSettings = field(default_factory=DerateSettings)
    op: Dict[str, Dict[str, float]] = field(default_factory=dict)      # refdes -> {I_op, P_op, Tj_op}
    unmapped_nets: List[str] = field(default_factory=list)
    ds_status: Dict[str, str] = field(default_factory=dict)      # MPN -> found | needs_confirmation | missing


_CAP_KEYS = [("tantalum", "capacitor_tantalum", r"tantal|\bta\b|CSR|CWR"), ("aluminum", "capacitor_aluminum", r"electrolytic|alumin|\bal\b|polymer\s+alum|alum\s+polymer"),
             ("film", "capacitor_film", r"film|polyprop|polyester|mylar"), ("ceramic", "capacitor_ceramic", r"x7r|x5r|c0g|np0|x7s|y5v|ceramic|mlcc|cer\b")]


def std_category(c: Component, kind: str = "") -> Tuple[str, str]:
    """Return (standard category id, assumption note)."""
    text = f"{c.type} {c.description} {c.value} {c.mpn}"
    cat = c.category
    if cat == "resistor":
        if re.search(r"wirewound|RWR|RER|wire\s*wound", text, re.I):
            return "resistor_wirewound", ""
        return "resistor_film", ""
    if cat == "capacitor":
        for _, key, rx in _CAP_KEYS:
            if re.search(rx, text, re.I):
                return key, ""
        return "capacitor_ceramic", "dielectric not stated - assumed ceramic (MLCC) [VERIFY]"
    if cat in ("inductor", "ferrite", "transformer"):
        return "magnetics", ""
    if cat == "diode" or cat == "led":
        return ("diode", "") if cat == "diode" else ("", "")
    if cat == "transistor":
        return "transistor", ""
    if cat == "ic":
        if kind in ("opamp", "ldo", "buck", "boost", "ref", "adc", "load_switch"):
            return "ic_linear", f"{kind} treated as linear/analog microcircuit class [VERIFY]"
        return "ic_digital", "digital microcircuit class assumed [VERIFY]" if kind == "" else ""
    if cat == "connector":
        return "connector", ""
    if cat == "relay":
        return "relay", ""
    if cat == "switch":
        return "switch", ""
    return "", ""


def _fmt_factor(e: dict) -> str:
    if e.get("overridden"):
        ov = ", ".join(f"{k}={v:g}" for k, v in e["override_values"].items())
        dv = e["default_values"].get("factor")
        return f"OVERRIDDEN {ov} (standard {'n/a' if dv is None else format(dv, 'g')})"
    return "standard default"


class DeratingEngine:
    def __init__(self, ctx: DerateContext):
        self.ctx = ctx
        self.t = ctx.topo
        self.s = ctx.settings
        self.rows: List[DerateRow] = []

    # ------------------------------------------------------------ public
    def run(self) -> List[DerateRow]:
        self.rows = []
        for rd in sorted(self.ctx.comps, key=_natkey):
            c = self.ctx.comps[rd]
            if c.category in SKIP_CATEGORIES:
                continue
            produced = self._component(c)
            if not produced:
                self._nc(c, "-", "none", "no derating check applicable / no operating data for this part type", std_cat="")
        self._partial_notes()
        return self.rows

    # ------------------------------------------------------------ helpers
    def _base(self, c: Component, check: str, param: str, std_cat: str) -> DerateRow:
        r = DerateRow(c.refdes, c.mpn, c.category, std_cat, check, param)
        r.standard, r.class_id = self.ctx.std.id, self.ctx.std.class_id
        return r

    def _nc(self, c: Component, check: str, param: str, reason: str, std_cat: str = "", net: str = "", pins: str = "", notes=None, rated=None):
        r = self._base(c, check, param, std_cat)
        r.status, r.reason, r.net, r.pins = "NOT-CHECKED", reason, net, pins
        r.notes = list(notes or [])
        r.rated = rated
        self.rows.append(r)
        return r

    def _op(self, c: Component, key: str) -> Optional[float]:
        return self.ctx.op.get(c.refdes, {}).get(key)

    def _evaluate(self, c: Component, std_cat: str, param: str, check: str, applied: float, rated_pv: ParamValue, unit: str, net: str,
                  pins: str, basis: str, notes: List[str], extra_cap: Optional[float] = None, cap_label: str = "") -> DerateRow:
        std = self.ctx.std
        e, sel_note = std.select(std_cat, param, self.s.ambient_c)
        r = self._base(c, check, param, std_cat)
        r.net, r.pins, r.applied, r.rated, r.unit, r.basis = net, pins, applied, rated_pv.value, unit, basis
        r.data_source = rated_pv.label()
        r.verify = rated_pv.verify
        r.notes = list(notes) + ([sel_note] if sel_note else [])
        if e is None:
            r.reason = f"no '{param}' factor for category '{std_cat}' in {std.name}"
            self.rows.append(r); return r
        r.factor_key = f"{std_cat}:{e['key']}"
        r.factor_state = "overridden" if e["overridden"] else "default"
        r.factor_detail = _fmt_factor(e)
        r.source_doc = e.get("source", "")
        if e.get("factor") is None:
            r.reason = f"no verified factor in {std.name} for {r.factor_key} [VERIFY] - enter one in the Factors panel"
            r.verify = "[VERIFY]"
            self.rows.append(r); return r
        allow, how = allowable(e, rated_pv.value, self.s.ambient_c if (e.get("curve") or e.get("tj_cap") is not None) else None)
        if extra_cap is not None and allow is not None and extra_cap < allow:
            allow, how = extra_cap, cap_label
        r.limit, r.allowable = e["factor"], allow
        r.ratio = applied / rated_pv.value if rated_pv.value else None
        r.margin = (allow - applied) / allow if allow else (-1.0 if applied > 0 else 0.0)
        if rated_pv.value <= 0:
            r.reason = "rated value is zero/negative"
            r.status = "NOT-CHECKED"
        elif applied > allow + 1e-12:
            r.status = "FAIL"
        elif applied > self.s.warn_fraction * allow:
            r.status = "WARN"
        else:
            r.status = "PASS"
        r.reason = r.reason or f"allowable = {how}"
        if e.get("curve") and param == "power":
            r.notes.append(f"temperature derating at Ta={self.s.ambient_c:g} C")
        if e.get("verify") and e.get("factor") is not None and not e["overridden"]:
            r.verify = (r.verify + " [VERIFY factor]").strip()
        self.rows.append(r)
        return r

    def _vrange(self, net: str) -> Optional[NetV]:
        nv = self.t.netv.get(net)
        return nv

    def _abs(self, nv: NetV) -> float:
        return max(abs(nv.lo or 0.0), abs(nv.hi or 0.0))

    def _delta(self, a: NetV, b: NetV) -> float:
        return max(abs((a.hi or 0) - (b.lo or 0)), abs((b.hi or 0) - (a.lo or 0)))

    def _basis(self, *nvs: NetV) -> str:
        order = ["external-interface-entered", "user-entered", "tracer-inferred", "rail map"]
        bs = {n.basis for n in nvs if n}
        for b in order:
            if b in bs:
                return b if len(bs) == 1 else " + ".join(sorted(bs))
        return ""

    def _unknown_reason(self, nets: List[str]) -> str:
        unk = [n for n in nets if n not in self.t.netv]
        um = [n for n in unk if n in self.ctx.unmapped_nets]
        parts = []
        if um:
            parts.append("unmapped net(s) " + ", ".join(um))
        other = [n for n in unk if n not in um]
        if other:
            parts.append("no voltage known for net(s) " + ", ".join(other))
        return "; ".join(parts) or "operating voltage unknown"

    def _rating(self, c: Component, param: str, std_cat: str, check: str, net: str = "", pins: str = "", unit: str = ""):
        pv = self.ctx.resolver.get(c, param)
        if pv is not None:
            return pv, None
        un = self.ctx.resolver.unconfirmed(c, param)
        if un:
            self._nc(c, check, "voltage", f"parsed datasheet value {param}={un['value']:g} (p.{un['page']}) awaiting your confirmation [VERIFY - parsed from datasheet]",
                     std_cat, net, pins, notes=["confirm it in the Datasheets tab to use it"])
        else:
            st = self.ctx.ds_status.get(c.mpn, "missing")
            cov = ("no MPN in BOM" if not c.mpn else
                   "datasheet file match is low confidence - confirm it in the Datasheets tab" if st == "needs_confirmation" else
                   "datasheet found but no value parsed - enter manually" if st == "found" else
                   "datasheet missing locally - add the PDF and Rescan, or enter manually")
            self._nc(c, check, "voltage", f"rating {param} missing ({cov})", std_cat, net, pins)
        return None, True

    # ------------------------------------------------------------ per-component dispatch
    def _component(self, c: Component) -> bool:
        n0 = len(self.rows)
        kind = self.t.kind.get(c.refdes, "")
        std_cat, assume = std_category(c, kind)
        notes = [assume] if assume else []
        cat = c.category
        if cat == "resistor":
            self._resistor(c, std_cat, notes)
        elif cat == "capacitor":
            self._capacitor(c, std_cat, notes)
        elif cat in ("inductor", "ferrite", "transformer"):
            self._magnetic(c, std_cat, notes)
        elif cat == "diode":
            self._diode(c, std_cat, notes)
        elif cat == "transistor":
            self._transistor(c, std_cat, notes)
        elif cat == "ic":
            self._ic(c, std_cat, kind, notes)
        elif cat == "connector":
            self._connector(c, std_cat, notes)
        elif cat in ("led", "fuse", "crystal", "relay", "switch", "varistor"):
            self._nc(c, "-", "none", f"no derating rows for '{cat}' in {self.ctx.std.name} for this part type - add rules/overrides or review manually", std_cat)
        else:
            self._nc(c, "-", "none", f"part type '{cat}' not recognised - set the Type column in the BOM", std_cat)
        return len(self.rows) > n0

    # ---- resistor
    def _resistor(self, c, std_cat, notes):
        tp = self.t.two_pin_nets(c.refdes)
        if not tp:
            self._nc(c, "Voltage/Power", "none", "resistor network / unusual pin count - evaluate manually", std_cat); return
        a, b = tp
        pins = ",".join(p.pin for p in self.t.nl.pins_of(c.refdes))
        R = parse_resistance(c.value)
        i_op = self._op(c, "I_op")
        va, vb = self._vrange(a), self._vrange(b)
        same_group = self.t.groups.get(a) == self.t.groups.get(b) and a != b
        net = f"{a} / {b}"
        if R is None or R <= 0:
            self._nc(c, "Power", "power", f"resistance value '{c.value}' could not be parsed", std_cat, net, pins); return
        if i_op is not None:
            dv, p_applied, basis = i_op * R, i_op * i_op * R, "user-entered"
            nts = notes + [f"operating current {i_op:g} A entered by user"]
        elif same_group:
            self._nc(c, "Power", "power", "series signal-path resistor: DC drop depends on load current (not inferable) - enter I_op in Operating conditions to check",
                     std_cat, net, pins, notes); return
        elif va is None or vb is None:
            self._nc(c, "Voltage/Power", "power", self._unknown_reason([a, b]), std_cat, net, pins, notes); return
        else:
            dv = self._delta(va, vb)
            p_applied, basis, nts = dv * dv / R, self._basis(va, vb), list(notes) + [f"worst-case drop {dv:g} V across {R:g} ohm"]
        ppv, _ = self._rating(c, "P_rated", std_cat, "Power", net, pins)
        if ppv is not None:
            self._evaluate(c, std_cat, "power", "Power", p_applied, ppv, "W", net, pins, basis, nts)
        vpv, _ = self._rating(c, "V_rated", std_cat, "Voltage", net, pins)
        if vpv is not None:
            cap = None; cl = ""
            e, _n = self.ctx.std.select(std_cat, "power", self.s.ambient_c)
            if ppv is not None and e and e.get("factor") is not None:
                pa, _h = allowable(e, ppv.value, self.s.ambient_c)
                if pa is not None:
                    cap, cl = math.sqrt(max(pa, 0) * R), "min(factor x Vrated, sqrt(P_derated x R)) per EEE-INST-002 R1 Table 4 Note 2"
            self._evaluate(c, std_cat, "voltage", "Voltage", dv, vpv, "V", net, pins, basis, nts,
                           extra_cap=cap if self.ctx.std.id == "eee-inst-002" else None, cap_label=cl)

    # ---- capacitor
    def _capacitor(self, c, std_cat, notes):
        tp = self.t.two_pin_nets(c.refdes)
        if not tp:
            self._nc(c, "Voltage", "voltage", "unusual pin count", std_cat); return
        a, b = tp
        pins = ",".join(p.pin for p in self.t.nl.pins_of(c.refdes))
        net = f"{a} / {b}"
        va, vb = self._vrange(a), self._vrange(b)
        if va is None or vb is None:
            self._nc(c, "Voltage", "voltage", self._unknown_reason([a, b]), std_cat, net, pins, notes); return
        dv = self._delta(va, vb)
        pv, miss = self._rating(c, "V_rated", std_cat, "Voltage", net, pins)
        if pv is None:
            return
        nts = list(notes)
        if std_cat == "capacitor_ceramic" and self.ctx.std.id == "eee-inst-002" and dv < 10 and pv.value < 100:
            nts.append("EEE-INST-002 Sec. C2 Table 4 Note 2: for <10 Vdc circuits use ceramic parts rated >=100 Vdc [VERIFY]")
        if std_cat == "capacitor_tantalum":
            nts.append("EEE-INST-002 Note 4: circuit series resistance >=0.1 ohm/V or 1 ohm (Grade 2) [VERIFY]")
        self._evaluate(c, std_cat, "voltage", "Voltage", dv, pv, "V", net, pins, self._basis(va, vb), nts)

    # ---- inductors / ferrites
    def _magnetic(self, c, std_cat, notes):
        i_op = self._op(c, "I_op")
        nets = ", ".join(self.t.nl.nets_of(c.refdes))
        if i_op is None:
            self._nc(c, "Current", "current", "operating current not entered (Operating conditions) - cannot check", std_cat, nets, notes=notes); return
        pv = self.ctx.resolver.get(c, "I_rated")
        if pv is None:
            self._nc(c, "Current", "current", "rated current missing", std_cat, nets, notes=notes); return
        e, _ = self.ctx.std.select(std_cat, "current", self.s.ambient_c)
        if e is None:
            self._nc(c, "Current", "current", f"no current factor for magnetics in {self.ctx.std.name} (EEE-INST-002 M1 uses hot-spot temperature) - review manually", std_cat, nets, notes=notes); return
        self._evaluate(c, std_cat, "current", "Current", i_op, pv, "A", nets, "", "user-entered", notes)

    # ---- diode
    def _diode(self, c, std_cat, notes):
        pins = self.t.nl.pins_of(c.refdes)
        names = {p.pin_name.upper(): p for p in pins if p.pin_name}
        an = names.get("A") or names.get("ANODE"); ca = names.get("K") or names.get("C") or names.get("CATHODE")
        nets = [p.net for p in pins]
        if an and ca and an.net != ca.net:
            va, vk = self._vrange(an.net), self._vrange(ca.net)
            net, ps = f"{an.net}(A) / {ca.net}(K)", f"{an.pin},{ca.pin}"
            if va is None or vk is None:
                self._nc(c, "Voltage (reverse)", "voltage", self._unknown_reason([an.net, ca.net]), std_cat, net, ps, notes); return
            rev = max(0.0, (vk.hi or 0) - (va.lo or 0))
            basis = self._basis(va, vk)
        else:
            vs = [self._vrange(n) for n in nets]
            if any(v is None for v in vs) or len(vs) < 2:
                self._nc(c, "Voltage (reverse)", "voltage", self._unknown_reason(nets), std_cat, " / ".join(nets), "", notes); return
            rev = self._delta(vs[0], vs[1]); basis = self._basis(*vs)
            net, ps = " / ".join(nets), ""
            notes = notes + ["anode/cathode pins not identified by name - worst-case magnitude used"]
        pv, miss = self._rating(c, "Vr_max", std_cat, "Voltage (reverse)", net, ps)
        if pv is not None:
            self._evaluate(c, std_cat, "voltage", "Voltage (reverse)", rev, pv, "V", net, ps, basis, notes)
        self._optional_current_power_tj(c, std_cat, net, notes, pcheck=False)

    def _optional_current_power_tj(self, c, std_cat, net, notes, pcheck=True):
        i_op, p_op, tj_op = self._op(c, "I_op"), self._op(c, "P_op"), self._op(c, "Tj_op")
        if i_op is not None:
            pv = self.ctx.resolver.get(c, "Id_max") or self.ctx.resolver.get(c, "I_rated")
            if pv:
                self._evaluate(c, std_cat, "current", "Current", i_op, pv, "A", net, "", "user-entered", notes + ["operating current entered by user"])
            else:
                self._nc(c, "Current", "current", "rated current missing (Id_max / If_max / I_rated)", std_cat, net)
        if p_op is not None and pcheck:
            pv = self.ctx.resolver.get(c, "Pd_max")
            if pv:
                self._evaluate(c, std_cat, "power", "Power", p_op, pv, "W", net, "", "user-entered", notes + ["dissipation entered by user"])
            else:
                self._nc(c, "Power", "power", "rated power missing (Pd_max)", std_cat, net)
        if tj_op is not None:
            pv = self.ctx.resolver.get(c, "Tj_max")
            if pv:
                self._evaluate(c, std_cat, "tj", "Junction temp", tj_op, pv, "C", net, "", "user-entered", notes + ["Tj entered by user (thermal analysis)"])
            else:
                self._nc(c, "Junction temp", "tj", "Tj_max missing", std_cat, net)

    # ---- transistor
    def _transistor(self, c, std_cat, notes):
        pins = self.t.nl.pins_of(c.refdes)
        names = {p.pin_name.upper(): p for p in pins if p.pin_name}
        d = names.get("D") or names.get("DRAIN") or names.get("C") or names.get("COLLECTOR")
        g = names.get("G") or names.get("GATE") or names.get("B") or names.get("BASE")
        s = names.get("S") or names.get("SOURCE") or names.get("E") or names.get("EMITTER")
        allnets = [p.net for p in pins]
        if d and s:
            vd, vs = self._vrange(d.net), self._vrange(s.net)
            net, ps = f"{d.net}(D) / {s.net}(S)", f"{d.pin},{s.pin}"
            if vd is None or vs is None:
                self._nc(c, "Vds/Vce", "voltage", self._unknown_reason([d.net, s.net]), std_cat, net, ps, notes)
            else:
                dv = self._delta(vd, vs)
                pv, _ = self._rating(c, "Vds_max", std_cat, "Vds/Vce", net, ps)
                if pv is not None:
                    self._evaluate(c, std_cat, "voltage", "Vds/Vce", dv, pv, "V", net, ps, self._basis(vd, vs), notes)
        else:
            vs_ = [self._vrange(n) for n in allnets]
            if any(v is None for v in vs_):
                self._nc(c, "Vds/Vce", "voltage", self._unknown_reason(allnets), std_cat, " / ".join(allnets), "", notes)
            else:
                dv = max(self._delta(a, b) for i, a in enumerate(vs_) for b in vs_[i + 1:]) if len(vs_) > 1 else 0
                pv, _ = self._rating(c, "Vds_max", std_cat, "Vds/Vce", " / ".join(allnets))
                if pv is not None:
                    self._evaluate(c, std_cat, "voltage", "Vds/Vce", dv, pv, "V", " / ".join(allnets), "", self._basis(*vs_),
                                   notes + ["drain/source pins not identified by name - worst-case pairwise voltage used"])
        if g and s:
            vg, vs2 = self._vrange(g.net), self._vrange(s.net)
            net, ps = f"{g.net}(G) / {s.net}(S)", f"{g.pin},{s.pin}"
            if vg is None or vs2 is None:
                self._nc(c, "Vgs", "vgs", self._unknown_reason([g.net, s.net]), std_cat, net, ps, notes)
            else:
                dv = self._delta(vg, vs2)
                pv = self.ctx.resolver.get(c, "Vgs_max")
                if pv is None:
                    self._nc(c, "Vgs", "vgs", "Vgs_max missing (datasheet missing locally / not entered)", std_cat, net, ps, notes)
                else:
                    self._evaluate(c, std_cat, "vgs", "Vgs", dv, pv, "V", net, ps, self._basis(vg, vs2), notes)
        elif not g:
            self._nc(c, "Vgs", "vgs", "gate pin not identified by pin name - assign pin names/roles", std_cat, " / ".join(allnets), "", notes)
        self._optional_current_power_tj(c, std_cat, " / ".join(allnets), notes)

    # ---- IC
    def _ic(self, c, std_cat, kind, notes):
        t = self.t
        rd = c.refdes
        pos, neg = t.supplies.get(rd, ([], []))
        pin_str = ",".join(p.pin for p in t.pins_with_role(rd, "supply_pos", "supply_neg"))
        if kind in t.kind.values() and kind:
            notes = notes + [f"identified as {kind} ({t.kind_source.get(rd, '')})"]
        if not pos:
            self._nc(c, "Supply voltage", "voltage", ("no supply pin identified (netlist has no pin names - assign roles in Pin roles)" if t.no_pin_names else "no power pin found"),
                     std_cat, "", "", notes)
        else:
            nvs = [self._vrange(n) for n in pos]
            if any(v is None or v.kind != "rail" for v in nvs):
                self._nc(c, "Supply voltage", "voltage", self._unknown_reason([n for n, v in zip(pos, nvs) if v is None or v.kind != "rail"]), std_cat, ", ".join(pos), pin_str, notes)
            else:
                hi = max(v.hi for v in nvs)
                lo = min([self._vrange(n).lo for n in neg if self._vrange(n)] or [0.0])
                applied = hi - lo
                net = ", ".join(pos + [n for n in neg if n not in pos and not t.is_ground(n)])
                pv, _ = self._rating(c, "Vcc_max", std_cat, "Supply voltage", net, pin_str)
                if pv is not None:
                    self._evaluate(c, std_cat, "voltage", "Supply voltage", applied, pv, "V", net, pin_str, self._basis(*nvs),
                                   notes + ([f"dual supply: {hi:g} V - ({lo:g} V) across the part"] if lo < 0 else []))
        # signal pins vs Vin_abs
        sig = {}
        for p in t.nl.pins_of(rd):
            role = t.role(rd, p.pin)
            if role in ("supply_pos", "supply_neg", "gnd", "out", "vout", "sw", "boot", "pgood"):
                continue
            nv = t.netv.get(p.net)
            if nv is not None and nv.kind in ("signal", "rail") and p.net not in pos:
                sig.setdefault(p.net, []).append(p.pin)
        if sig:
            pv = self.ctx.resolver.get(c, "Vin_abs")
            if pv is None:
                un = self.ctx.resolver.unconfirmed(c, "Vin_abs")
                msg = (f"parsed Vin_abs={un['value']:g} awaiting confirmation [VERIFY - parsed from datasheet]" if un
                       else "input-pin rating Vin_abs missing - enter it or add the datasheet")
                self._nc(c, "Input pin voltage", "voltage", msg + " (nets: " + ", ".join(sig) + ")", std_cat, ", ".join(sig), "", notes)
            else:
                for net, ps in sig.items():
                    nv = t.netv[net]
                    self._evaluate(c, std_cat, "voltage", "Input pin voltage", self._abs(nv), pv, "V", net, ",".join(ps), nv.basis,
                                   notes + [f"range {nv.lo:g}..{nv.hi:g} V: {nv.detail}"])
        # op-amp input common-mode range (entered by the engineer; not derivable from the netlist)
        if kind == "opamp":
            ins = [(p.net, t.netv.get(p.net)) for p in t.pins_with_role(rd, "in_p", "in_n")]
            ins = [(n, v) for n, v in ins if v is not None]
            if ins:
                lo_pv, hi_pv = self.ctx.resolver.get(c, "Vcm_min"), self.ctx.resolver.get(c, "Vcm_max")
                if lo_pv is None or hi_pv is None:
                    self._nc(c, "Input common-mode range", "voltage", "input common-mode range (Vcm_min/Vcm_max) not entered - not derivable from the netlist",
                             std_cat, ", ".join(n for n, _ in ins), "", notes)
                else:
                    for n, v in ins:
                        r = self._base(c, "Input common-mode range", "voltage", std_cat)
                        r.net, r.applied, r.unit, r.basis = n, self._abs(v), "V", v.basis
                        r.rated, r.data_source = hi_pv.value, hi_pv.label()
                        ok = v.lo >= lo_pv.value - 1e-12 and v.hi <= hi_pv.value + 1e-12
                        r.status = "PASS" if ok else "FAIL"
                        r.reason = f"net range {v.lo:g}..{v.hi:g} V vs allowed {lo_pv.value:g}..{hi_pv.value:g} V (datasheet range, no derating factor)"
                        r.notes = list(notes)
                        self.rows.append(r)
        # power
        if kind == "ldo":
            i_op = self._op(c, "I_op")
            ri = t.regs.get(rd)
            vin = max([t.netv[n].hi for n in (ri.vin if ri else []) if n in t.netv and t.netv[n].hi is not None] or [None]) if ri else None
            vout = max([t.netv[n].hi for n in (ri.vout if ri else []) if n in t.netv and t.netv[n].hi is not None] or [None]) if ri else None
            if i_op is None:
                self._nc(c, "Power", "power", "LDO dissipation needs operating current (enter I_op) - not assumed", std_cat, "", "", notes)
            elif vin is None or vout is None:
                self._nc(c, "Power", "power", "LDO Vin/Vout not both defined", std_cat, "", "", notes)
            else:
                pv = self.ctx.resolver.get(c, "Pd_max")
                if pv is None:
                    self._nc(c, "Power", "power", "Pd_max missing", std_cat, "", "", notes)
                else:
                    self._evaluate(c, std_cat, "power", "Power", max(vin - vout, 0) * i_op, pv, "W", "", "", "user-entered", notes + [f"P=(Vin-Vout)*Iout=({vin:g}-{vout:g})*{i_op:g}"])
        else:
            self._optional_current_power_tj(c, std_cat, "", notes)

    # ---- connector
    def _connector(self, c, std_cat, notes):
        nets = [n for n in self.t.nl.nets_of(c.refdes) if not self.t.is_ground(n)]
        vs = [(n, self._vrange(n)) for n in nets]
        known = [(n, v) for n, v in vs if v is not None]
        unknown = [n for n, v in vs if v is None]
        if not known:
            self._nc(c, "Voltage", "voltage", self._unknown_reason(unknown) + " - enter the external interface range in Inputs", std_cat, ", ".join(nets), "", notes); return
        worst_n, worst = max(known, key=lambda x: self._abs(x[1]))
        pv, _ = self._rating(c, "V_rated", std_cat, "Voltage", worst_n)
        if pv is None:
            return
        nt = list(notes)
        if unknown:
            nt.append("not evaluated (voltage unknown): " + ", ".join(unknown))
        self._evaluate(c, std_cat, "voltage", "Voltage", self._abs(worst), pv, "V", worst_n, "", worst.basis, nt)

    # ---- partial-check notes
    def _partial_notes(self):
        """Parts touching both mapped rails and unmapped nets are evaluated against the mapped rails only - say so."""
        um = set(self.ctx.unmapped_nets)
        evaluated = {r.refdes for r in self.rows if r.status in ("PASS", "WARN", "FAIL")}
        for r in self.rows:
            nets = self.t.nl.nets_of(r.refdes)
            touch_um = [n for n in nets if n in um]
            touch_ok = [n for n in nets if n in self.t.netv and n not in um and not self.t.is_ground(n)]
            if touch_um and touch_ok and r.refdes in evaluated:
                r.partial = True
                r.notes.append("PARTIALLY CHECKED: also connected to unmapped net(s) " + ", ".join(touch_um) + " - only the mapped rails were evaluated")


def _natkey(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def summarize(rows: List[DerateRow]) -> Dict[str, int]:
    out = {"PASS": 0, "WARN": 0, "FAIL": 0, "NOT-CHECKED": 0}
    for r in rows:
        out[r.status] = out.get(r.status, 0) + 1
    return out


def failure_table(rows: List[DerateRow]) -> List[DerateRow]:
    """FAIL (and WARN) rows sorted by worst margin first."""
    bad = [r for r in rows if r.status in ("FAIL",)]
    return sorted(bad, key=lambda r: (r.margin if r.margin is not None else 0))
