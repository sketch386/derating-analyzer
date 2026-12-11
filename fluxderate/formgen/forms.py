"""Dynamic, schematic-specific input form: lists ONLY what this design needs, grouped by category.
Unknown required items are flagged 'needed' (they block the related checks) - never defaulted silently."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from ..model import Component
from ..partsdb.datasheets import CoverageRow
from ..partsdb.mpn_match import normalize_mpn
from ..partsdb.params import PARAMS
from ..partsdb.resolver import ParamResolver, part_key
from ..tracer.topology import Topology
from ..tracer.unmapped import UnmappedNet

CATEGORIES = ["Power Rails", "External Interfaces", "Analog Signal Bounds", "Component Absolute Maximums"]


@dataclass
class FormItem:
    id: str
    category: str
    label: str
    target: str                    # net name or part key
    param: str                     # rail_voltage | net_min | net_max | part param name | pin_roles | I_op
    unit: str = "V"
    required: bool = True
    value: Optional[float] = None
    status: str = "needed"         # needed | confirm | ok
    reason: str = ""
    store: Tuple = ()              # how to persist: ('rail', net) | ('net_bound', net, 'min'|'max', kind) | ('part_param', key, param)
    refdes: List[str] = field(default_factory=list)
    datasheet: str = ""            # '', 'missing', 'found', 'found-unconfirmed', 'needs-match-confirmation'
    source_note: str = ""


@dataclass
class Form:
    items: List[FormItem] = field(default_factory=list)

    def by_category(self) -> Dict[str, List[FormItem]]:
        out = {c: [] for c in CATEGORIES}
        for it in self.items:
            out.setdefault(it.category, []).append(it)
        return out

    def blocking(self) -> List[FormItem]:
        return [i for i in self.items if i.required and i.status == "needed"]

    def to_rows(self) -> List[dict]:
        return [dict(category=i.category, target=i.target, parts=",".join(i.refdes), field=i.param, label=i.label, unit=i.unit,
                     value="" if i.value is None else i.value, status=i.status, required="yes" if i.required else "no",
                     reason=i.reason, datasheet=i.datasheet) for i in self.items]


def needed_params(c: Component, topo: Topology, op: Dict[str, dict]) -> List[Tuple[str, str]]:
    """[(param, why)] the engine needs for this component."""
    rd, cat = c.refdes, c.category
    out: List[Tuple[str, str]] = []
    if cat == "resistor":
        tp = topo.two_pin_nets(rd)
        same = tp and topo.groups.get(tp[0]) == topo.groups.get(tp[1]) and tp[0] != tp[1]
        if tp and (not same or op.get(rd, {}).get("I_op") is not None):
            out += [("P_rated", "resistor power check"), ("V_rated", "resistor voltage check")]
    elif cat == "capacitor":
        out.append(("V_rated", "capacitor voltage check"))
    elif cat == "diode":
        out.append(("Vr_max", "diode reverse voltage"))
    elif cat == "transistor":
        out.append(("Vds_max", "Vds / Vce"))
        if any((p.pin_name or "").upper() in ("G", "GATE", "B", "BASE") for p in topo.nl.pins_of(rd)):
            out.append(("Vgs_max", "gate-source voltage"))
    elif cat == "ic":
        if any(n in topo.netv for n in topo.supplies.get(rd, ([], []))[0]):
            out.append(("Vcc_max", "supply voltage"))
        sig = any(topo.role(rd, p.pin) not in ("supply_pos", "supply_neg", "gnd", "out", "vout", "sw", "boot", "pgood") and p.net in topo.netv
                  and topo.netv[p.net].kind in ("signal", "rail") and p.net not in topo.supplies.get(rd, ([], []))[0] for p in topo.nl.pins_of(rd))
        if sig:
            out.append(("Vin_abs", "input-pin voltage"))
        if topo.kind.get(rd) == "opamp":
            out += [("Vcm_min", "input common-mode range"), ("Vcm_max", "input common-mode range")]
        if topo.kind.get(rd) == "ldo":
            out += [("Pd_max", "LDO dissipation")]
    elif cat == "connector":
        out.append(("V_rated", "connector working voltage"))
    return out


def generate_form(comps: Dict[str, Component], topo: Topology, topo_prov: Topology, unmapped: List[UnmappedNet], resolver: ParamResolver,
                  coverage: Optional[List[CoverageRow]] = None, net_bounds: Optional[Dict[str, dict]] = None,
                  op: Optional[Dict[str, dict]] = None) -> Form:
    form = Form()
    net_bounds = net_bounds or {}
    op = op or {}
    cov = {r.mpn: r for r in (coverage or []) if r.mpn}
    um_nets = {u.net for u in unmapped}

    # ---- 1. Power rails
    for u in unmapped:
        prop = topo.proposals.get(u.net) or topo_prov.proposals.get(u.net)
        if prop and prop.voltage is not None:
            form.items.append(FormItem(f"rail:{u.net}", "Power Rails", f"Rail voltage of net '{u.net}'", u.net, "rail_voltage", "V", True, prop.voltage,
                                       "confirm", f"inferred ({prop.source}, {prop.confidence}): {prop.detail}", ("rail", u.net), u.components))
        else:
            why = u.reason + (f"; suggestion: {u.suggestion}" if u.suggestion else "")
            form.items.append(FormItem(f"rail:{u.net}", "Power Rails", f"Rail voltage of net '{u.net}'", u.net, "rail_voltage", "V", True, None, "needed", why,
                                       ("rail", u.net), u.components))
    for n, nv in sorted(topo.netv.items()):
        if nv.kind == "rail" and n not in um_nets:
            form.items.append(FormItem(f"rail:{n}", "Power Rails", f"Rail voltage of net '{n}'", n, "rail_voltage", "V", False, nv.nominal, "ok",
                                       f"defined: {nv.detail}", ("rail", n)))
    for rd, ri in topo.regs.items():
        for what in ri.unresolved:
            if what == "Vref":
                key = part_key(comps[rd])
                form.items.append(FormItem(f"part:{key}:Vref", "Power Rails", f"{rd} ({comps[rd].mpn or comps[rd].value}) feedback reference Vref",
                                           key, "Vref", "V", False, None, "needed",
                                           "FB divider found but Vref unknown - enter it to estimate the output voltage (otherwise define the output rail directly)",
                                           ("part_param", key, "Vref"), [rd]))
            else:
                form.items.append(FormItem(f"pins:{rd}", "Power Rails", f"{rd} pin roles ({what})", rd, "pin_roles", "", True, None, "needed",
                                           "regulator detected but pin functions could not be determined - assign VIN/VOUT/SW/FB roles", ("pin_roles", rd), [rd]))

    # ---- 2. External interfaces (connector nets)
    seen_ext = set()
    for rd, c in sorted(comps.items()):
        if c.category != "connector" or rd not in topo.nl.components:
            continue
        for n in topo.nl.nets_of(rd):
            if n in seen_ext or topo.is_ground(n):
                continue
            nv = topo.netv.get(n)
            if nv is not None and nv.kind == "rail":
                continue
            seen_ext.add(n)
            nb = net_bounds.get(n)
            if nb:
                vals = (nb.get("min"), nb.get("max"))
            elif nv is not None:
                vals = None
            else:
                vals = (None, None)
            if nb or nv is None:
                for k, v in (("min", (nb or {}).get("min")), ("max", (nb or {}).get("max"))):
                    form.items.append(FormItem(f"ext:{n}:{k}", "External Interfaces", f"Expected {k} voltage on external net '{n}' (connector {rd})", n,
                                               "net_" + k, "V", True, v, "ok" if v is not None else "needed",
                                               "" if v is not None else "external interface - voltage unknown (no downstream active component visible to infer it)",
                                               ("net_bound", n, k, "external"), [rd]))
            else:
                form.items.append(FormItem(f"ext:{n}", "External Interfaces", f"External net '{n}' (connector {rd})", n, "net_info", "V", False, nv.hi, "ok",
                                           f"range {nv.lo:g}..{nv.hi:g} V inferred from {nv.detail} - enter real external limits if wider", ("net_bound", n, "max", "external"), [rd]))

    # ---- 3. Analog signal bounds
    opamp_inputs = {}
    for rd, k in topo.kind.items():
        if k == "opamp":
            for p in topo.pins_with_role(rd, "in_p", "in_n"):
                opamp_inputs.setdefault(p.net, []).append(rd)
    adc_inputs = {}
    for rd in comps:
        for p in topo.pins_with_role(rd, "ainput"):
            adc_inputs.setdefault(p.net, []).append(rd)
    for n, rds in sorted({**adc_inputs, **opamp_inputs}.items()):
        if n in seen_ext or n in topo.netv and topo.netv[n].kind != "signal":
            continue
        group = topo.group_members.get(topo.groups.get(n, n), [n])
        if any(g in seen_ext for g in group):
            continue
        nv = topo.netv.get(n)
        nb = net_bounds.get(n)
        if nv is not None and not nb:
            form.items.append(FormItem(f"ana:{n}", "Analog Signal Bounds", f"Signal range of net '{n}'", n, "net_info", "V", False, nv.hi, "ok",
                                       f"inferred {nv.lo:g}..{nv.hi:g} V ({nv.detail})", ("net_bound", n, "max", "signal"), rds))
            continue
        for k in ("min", "max"):
            v = (nb or {}).get(k)
            form.items.append(FormItem(f"ana:{n}:{k}", "Analog Signal Bounds", f"Expected {k} voltage on analog net '{n}'", n, "net_" + k, "V", True, v,
                                       "ok" if v is not None else "needed",
                                       "" if v is not None else "analog net with no inferable driver (op-amp output / IC supply) - enter expected range",
                                       ("net_bound", n, k, "signal"), rds))
    for n in sorted(topo.netv):                           # nets with signal notes that remained unknown
        pass

    # ---- 4. Component absolute maximums
    needs: Dict[str, dict] = {}
    for rd, c in sorted(comps.items()):
        if rd not in topo.nl.components and rd not in comps:
            continue
        for param, why in needed_params(c, topo, op):
            if resolver.get(c, param) is not None:
                continue
            key = part_key(c)
            e = needs.setdefault((key, param), {"c": c, "why": why, "refs": []})
            e["refs"].append(rd)
    for (key, param), e in sorted(needs.items()):
        c = e["c"]
        unit = PARAMS.get(param, ("", ""))[0]
        un = resolver.unconfirmed(c, param)
        cv = cov.get(c.mpn)
        ds = ""
        reason = f"needed for {e['why']}"
        if un:
            ds = "found-unconfirmed"
            form.items.append(FormItem(f"part:{key}:{param}", "Component Absolute Maximums", f"{c.mpn or c.value} {param}", key, param, unit, True, un["value"],
                                       "confirm", f"parsed from datasheet p.{un['page']}: \"{(un['snippet'] or '')[:80]}\" [VERIFY - parsed from datasheet]",
                                       ("part_param", key, param), e["refs"], ds))
            continue
        if not c.mpn:
            ds = ""
            reason += "; no MPN in BOM"
        elif cv is None or cv.status == "missing":
            ds = "missing"
            reason += "; datasheet missing - add the PDF to the datasheet folder and Rescan, or enter manually"
        elif cv.status == "needs_confirmation":
            ds = "needs-match-confirmation"
            reason += f"; datasheet file match for '{c.mpn}' is low confidence ({cv.path}) - confirm the match"
        else:
            ds = "found"
            reason += "; datasheet found but no value could be parsed - enter manually"
        form.items.append(FormItem(f"part:{key}:{param}", "Component Absolute Maximums", f"{c.mpn or (c.value + ' ' + c.refdes)} - {param} ({PARAMS.get(param, ('', param))[1]})",
                                   key, param, unit, True, None, "needed", reason, ("part_param", key, param), e["refs"], ds))
    return form


def apply_item(project, item: FormItem, value: float, comps: Optional[Dict[str, Component]] = None) -> None:
    """Persist a form entry into the project data (rails / net bounds / part params)."""
    st = item.store
    if not st:
        raise ValueError("this item cannot be stored directly")
    if st[0] == "rail":
        project.set_rail(st[1], value, notes=f"entered/confirmed in Inputs form ({item.status})")
    elif st[0] == "net_bound":
        project.set_net_bound(st[1], st[2], value, st[3])
    elif st[0] == "part_param":
        unit = PARAMS.get(st[2], ("", ""))[0]
        project.data["part_params"].setdefault(st[1], {})[st[2]] = {"value": value, "unit": unit, "note": "entered in Inputs form"}
