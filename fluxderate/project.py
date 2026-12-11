"""Project file (project.derate.json): everything the engineer entered, so results are reproducible and auditable."""
from __future__ import annotations
import copy, hashlib, json, os
from typing import Any, Dict, Optional
from .rails.railmap import Rail, RailMap

PROJECT_VERSION = 1


def sha256_file(path: str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def default_data() -> Dict[str, Any]:
    return {
        "version": PROJECT_VERSION, "name": "Untitled project",
        "files": {"netlist": "", "bom": "", "rails": "", "pin_names": ""},
        "bom_mapping": {},
        "ambient_c": 25.0, "warn_fraction": 0.9, "temp_margin_c": 10.0,
        "rails": [], "pin_roles": {}, "power_pins": {}, "part_families": [],
        "net_bounds": {}, "part_params": {}, "op_conditions": {},
        "datasheet_confirmed": {},
        "standard": {},                        # StandardSet.to_project_block()
        "fmea": {"edits": {}, "manual_rows": [], "deleted": [], "merged": {}, "last_keys": [], "thresholds": {"red": 200, "yellow": 100, "sev_flag": 9},
                 "safety_critical": {"nets": [], "parts": []}, "flight_class1_weighting": True},
        "eee": {"profile": "class1_flight", "requirements_override": {}, "rad_profile": {}, "waivers": {}, "confirmed_matches": {}, "category_overrides": {}},
        "reviewer": "",
        "accept_inferred_cli": False,
    }


class Project:
    def __init__(self, data: Optional[dict] = None, path: str = ""):
        d = default_data()
        if data:
            self._merge(d, data)
        self.data = d
        self.path = path

    @staticmethod
    def _merge(base: dict, new: dict) -> None:
        for k, v in new.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict) and k not in ("part_params", "net_bounds", "pin_roles", "op_conditions",
                                                                                  "power_pins", "datasheet_confirmed", "standard", "bom_mapping"):
                Project._merge(base[k], v)
            else:
                base[k] = copy.deepcopy(v)

    # ---- io
    @staticmethod
    def load(path: str) -> "Project":
        data = json.load(open(path, encoding="utf-8"))
        p = Project(data, path)
        base = os.path.dirname(os.path.abspath(path))
        for k, v in p.data["files"].items():                    # resolve relative paths against the project folder
            if v and not os.path.isabs(v):
                p.data["files"][k] = os.path.normpath(os.path.join(base, v))
        return p

    def save(self, path: str = "") -> str:
        path = path or self.path
        if not path:
            raise ValueError("no project path")
        base = os.path.dirname(os.path.abspath(path))
        out = copy.deepcopy(self.data)
        for k, v in out["files"].items():
            if v:
                try:
                    out["files"][k] = os.path.relpath(v, base)
                except ValueError:                              # different drive on Windows
                    pass
        json.dump(out, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        self.path = path
        return path

    # ---- accessors
    @property
    def files(self) -> dict:
        return self.data["files"]

    def rail_map(self) -> RailMap:
        return RailMap.from_list(self.data["rails"])

    def set_rail_map(self, rm: RailMap) -> None:
        self.data["rails"] = [dict(r.to_dict(), source=r.source) for r in rm.rails]

    def set_rail(self, net: str, voltage: float, domain: str = "", notes: str = "", source: str = "user") -> None:
        rm = self.rail_map()
        rm.add(Rail(net=net, voltage=voltage, domain=domain or net, notes=notes, source=source))
        self.set_rail_map(rm)

    def set_net_bound(self, net: str, which: str, value: float, kind: str = "signal") -> None:
        nb = self.data["net_bounds"].setdefault(net, {})
        nb[which] = value
        nb["kind"] = kind

    def set_op(self, refdes: str, key: str, value: Optional[float]) -> None:
        d = self.data["op_conditions"].setdefault(refdes, {})
        if value is None:
            d.pop(key, None)
        else:
            d[key] = value

    def hashes(self) -> Dict[str, str]:
        return {k: sha256_file(v) for k, v in self.files.items() if v}
