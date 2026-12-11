"""Rail definition layer: net name (or wildcard / alias) -> voltage, domain, optional min/max.
YAML is primary (PyYAML optional); CSV is the always-available alternative."""
from __future__ import annotations
import csv, fnmatch, io, re
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple
from ..model import is_ground_name

try:
    import yaml  # type: ignore
except Exception:  # PyYAML is optional
    yaml = None


@dataclass
class Rail:
    net: str                       # exact name or wildcard pattern (VBUS*)
    voltage: Optional[float] = None
    domain: str = ""
    vmin: Optional[float] = None
    vmax: Optional[float] = None
    aliases: List[str] = field(default_factory=list)
    notes: str = ""
    source: str = "user"           # user | accepted_suggestion | file

    @property
    def lo(self) -> Optional[float]:
        return self.vmin if self.vmin is not None else self.voltage

    @property
    def hi(self) -> Optional[float]:
        return self.vmax if self.vmax is not None else self.voltage

    def is_wildcard(self) -> bool:
        return any(c in self.net for c in "*?[")

    def to_dict(self) -> dict:
        d = {"net": self.net, "voltage": self.voltage, "domain": self.domain}
        if self.vmin is not None: d["min"] = self.vmin
        if self.vmax is not None: d["max"] = self.vmax
        if self.aliases: d["aliases"] = list(self.aliases)
        if self.notes: d["notes"] = self.notes
        return d


def _f(x) -> Optional[float]:
    if x is None or x == "":
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().rstrip("Vv").strip()
    try:
        return float(s)
    except ValueError:
        m = re.match(r"^(\d+)V(\d+)$", str(x).strip(), re.I)
        if m:
            return float(f"{m.group(1)}.{m.group(2)}")
        raise ValueError(f"bad voltage '{x}'")


class RailMap:
    def __init__(self, rails: Optional[List[Rail]] = None):
        self.rails: List[Rail] = list(rails or [])

    def add(self, rail: Rail) -> None:
        self.remove(rail.net)
        self.rails.append(rail)

    def remove(self, net: str) -> None:
        self.rails = [r for r in self.rails if r.net.lower() != net.lower()]

    def match(self, net: str) -> Optional[Rail]:
        n = net.lower()
        for r in self.rails:                                  # exact
            if not r.is_wildcard() and r.net.lower() == n:
                return r
        for r in self.rails:                                  # alias
            if any(a.lower() == n for a in r.aliases):
                return r
        best, blen = None, -1
        for r in self.rails:                                  # wildcard: longest literal part wins
            pats = [r.net] + list(r.aliases)
            for p in pats:
                if any(c in p for c in "*?[") and fnmatch.fnmatchcase(n, p.lower()):
                    lit = len(re.sub(r"[*?\[\]]", "", p))
                    if lit > blen:
                        best, blen = r, lit
        return best

    def voltage_of(self, net: str) -> Optional[Rail]:
        r = self.match(net)
        if r is not None and r.voltage is None and r.vmin is None and r.vmax is None:
            return None
        return r

    # ---- serialisation ----
    def to_list(self) -> List[dict]:
        return [r.to_dict() for r in self.rails]

    @staticmethod
    def from_list(items) -> "RailMap":
        rm = RailMap()
        for it in items or []:
            rm.rails.append(Rail(net=str(it["net"]), voltage=_f(it.get("voltage")), domain=str(it.get("domain") or ""),
                                 vmin=_f(it.get("min", it.get("vmin"))), vmax=_f(it.get("max", it.get("vmax"))),
                                 aliases=list(it.get("aliases") or []), notes=str(it.get("notes") or ""),
                                 source=str(it.get("source") or "file")))
        return rm

    def to_yaml(self) -> str:
        if yaml is None:
            raise RuntimeError("PyYAML is not installed (pip install PyYAML). Use CSV export instead.")
        return "# Rail definitions: net name -> voltage (V). Wildcards allowed (VBUS*).\n" + \
            yaml.safe_dump({"rails": self.to_list()}, sort_keys=False, allow_unicode=True)

    @staticmethod
    def from_yaml(text: str) -> "RailMap":
        if yaml is None:
            raise RuntimeError("PyYAML is not installed (pip install PyYAML). Use the CSV format instead.")
        data = yaml.safe_load(text) or {}
        r = data.get("rails", data) if isinstance(data, dict) else data
        if isinstance(r, dict):                                # short form  Vbus: 28   or  Vbus: "28V"
            items = []
            for k, v in r.items():
                if isinstance(v, dict):
                    v = dict(v); v.setdefault("net", k); items.append(v)
                else:
                    items.append({"net": k, "voltage": v})
            r = items
        return RailMap.from_list(r)

    def to_csv(self) -> str:
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["net", "voltage", "domain", "min", "max", "aliases", "notes"])
        for r in self.rails:
            w.writerow([r.net, "" if r.voltage is None else r.voltage, r.domain, "" if r.vmin is None else r.vmin,
                        "" if r.vmax is None else r.vmax, ";".join(r.aliases), r.notes])
        return out.getvalue()

    @staticmethod
    def from_csv(text: str) -> "RailMap":
        rm = RailMap()
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            return rm
        hdr = [h.strip().lower() for h in rows[0]]
        if "net" not in hdr:
            raise ValueError("rail CSV needs a 'net' column (net,voltage,domain,min,max,aliases,notes)")
        for r in rows[1:]:
            if not any(c.strip() for c in r):
                continue
            d = {hdr[i]: r[i].strip() for i in range(min(len(hdr), len(r)))}
            if not d.get("net"):
                continue
            rm.rails.append(Rail(net=d["net"], voltage=_f(d.get("voltage")), domain=d.get("domain", ""), vmin=_f(d.get("min")),
                                 vmax=_f(d.get("max")), aliases=[a for a in re.split(r"[;|]", d.get("aliases", "")) if a.strip()],
                                 notes=d.get("notes", ""), source="file"))
        return rm

    @staticmethod
    def load(path: str) -> "RailMap":
        text = open(path, encoding="utf-8-sig").read()
        if path.lower().endswith((".yaml", ".yml")):
            return RailMap.from_yaml(text)
        if path.lower().endswith(".csv"):
            return RailMap.from_csv(text)
        raise ValueError("rail file must be .yaml/.yml or .csv")

    def save(self, path: str) -> None:
        if path.lower().endswith((".yaml", ".yml")):
            open(path, "w", encoding="utf-8").write(self.to_yaml())
        else:
            open(path, "w", encoding="utf-8", newline="").write(self.to_csv())
