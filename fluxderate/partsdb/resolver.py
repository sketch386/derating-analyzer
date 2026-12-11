"""Resolve a rating/parameter for a component: project manual > BOM column > global manual > parsed datasheet (CONFIRMED only) > seed generic."""
from __future__ import annotations
import re
from dataclasses import dataclass
from typing import Dict, List, Optional
from ..model import Component
from .db import PartsDB
from .mpn_match import normalize_mpn
from .params import VERIFY_TAGS

ALIASES = {  # fallback chains
    "Vr_max": ["Vr_max", "V_rated"],
    "Vds_max": ["Vds_max", "Vce_max", "V_rated"],
    "Vce_max": ["Vce_max", "Vds_max", "V_rated"],
    "Pd_max": ["Pd_max", "P_rated"],
    "P_rated": ["P_rated", "Pd_max"],
    "V_rated": ["V_rated", "Vr_max", "Vcc_max"],
    "Id_max": ["Id_max", "Ic_max", "I_rated", "If_max"],
    "I_rated": ["I_rated", "Id_max", "If_max"],
}
PKG_RE = re.compile(r"(?<!\d)(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)")


@dataclass
class ParamValue:
    param: str
    value: float
    unit: str
    source: str            # project_manual | bom | global_manual | parsed_datasheet | seed_generic
    verify: str = ""       # [VERIFY ...] tag text
    detail: str = ""
    confirmed: bool = True

    def label(self) -> str:
        names = {"project_manual": "manual entry (project)", "bom": "BOM", "global_manual": "manual entry (global DB)",
                 "parsed_datasheet": "parsed datasheet (confirmed)", "seed_generic": "seed generic"}
        return names.get(self.source, self.source) + (" " + self.verify if self.verify else "")


def part_key(comp: Component) -> str:
    return normalize_mpn(comp.mpn) if comp.mpn else "REF:" + comp.refdes


class ParamResolver:
    def __init__(self, db: Optional[PartsDB], project_params: Optional[Dict[str, Dict[str, dict]]] = None):
        self.db = db
        self.pp = project_params if project_params is not None else {}

    def generic_key(self, comp: Component) -> str:
        m = PKG_RE.search(comp.package or comp.footprint or "")
        if comp.category == "resistor" and m:
            return "GENERIC:RES_" + m.group(1)
        return ""

    def _lookup(self, comp: Component, param: str) -> Optional[ParamValue]:
        for key in (("REF:" + comp.refdes), (normalize_mpn(comp.mpn) if comp.mpn else None)):
            if key and param in self.pp.get(key, {}):
                e = self.pp[key][param]
                if e.get("value") is not None:
                    return ParamValue(param, float(e["value"]), e.get("unit", ""), "project_manual", "", e.get("note", ""))
        bom_map = {"V_rated": comp.rated_voltage, "P_rated": comp.rated_power, "I_rated": comp.rated_current, "T_max": comp.max_temp}
        if bom_map.get(param) is not None:
            return ParamValue(param, bom_map[param], "", "bom", "", "from BOM column")
        if self.db is not None and comp.mpn:
            rows = [r for r in self.db.get_params(comp.mpn) if r["param"] == param and r["value"] is not None]
            for src, name in (("manual_entry", "global_manual"), ("parsed_datasheet", "parsed_datasheet")):
                for r in rows:
                    if r["source"] == src and r["confirmed"]:
                        return ParamValue(param, r["value"], r["unit"], name, "", f"p.{r['page']}" if r["page"] else "")
        if self.db is not None:
            gk = self.generic_key(comp)
            if gk:
                for r in self.db.get_params(gk):
                    if r["param"] == param and r["value"] is not None:
                        return ParamValue(param, r["value"], r["unit"], "seed_generic", VERIFY_TAGS["seed_generic"], r["note"] or "")
        return None

    def get(self, comp: Component, param: str) -> Optional[ParamValue]:
        for p in ALIASES.get(param, [param]):
            v = self._lookup(comp, p)
            if v is not None:
                return v
        return None

    def unconfirmed(self, comp: Component, param: str) -> Optional[dict]:
        """Parsed-from-datasheet value that exists but is not confirmed yet (so it is NOT used)."""
        if self.db is None or not comp.mpn:
            return None
        for p in ALIASES.get(param, [param]):
            for r in self.db.get_params(comp.mpn):
                if r["param"] == p and r["source"] == "parsed_datasheet" and not r["confirmed"] and r["value"] is not None:
                    return r
        return None

    def lookup_fn(self, comps: Dict[str, Component]):
        def f(rd: str, param: str) -> Optional[float]:
            c = comps.get(rd)
            if c is None:
                return None
            if param == "Vout":
                for key in ("REF:" + rd, normalize_mpn(c.mpn) if c.mpn else None):
                    if key and "Vout" in self.pp.get(key, {}):
                        return self.pp[key]["Vout"].get("value")
                return None
            v = self.get(c, param)
            return v.value if v else None
        return f

    def set_project_param(self, comp: Component, param: str, value: Optional[float], unit: str = "", note: str = "") -> None:
        key = "REF:" + comp.refdes if not comp.mpn else normalize_mpn(comp.mpn)
        if value is None:
            self.pp.get(key, {}).pop(param, None)
            return
        self.pp.setdefault(key, {})[param] = {"value": value, "unit": unit, "note": note}
