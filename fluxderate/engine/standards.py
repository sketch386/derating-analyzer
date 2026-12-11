"""Data-driven derating standards (JSON in fluxderate/standards/), class/level selection and per-factor overrides.
The project stores id, class, file hash, overrides AND a snapshot of the factor set, so a saved project re-applies exactly
the factors it was analysed with (design-review traceability)."""
from __future__ import annotations
import copy, hashlib, json, os
from typing import Dict, List, Optional, Tuple

STD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "standards")
DEFAULT_STANDARD = "eee-inst-002"
OVERRIDABLE = ("factor", "t1", "t2", "tj_cap", "minus")


def list_standards(std_dir: str = STD_DIR) -> List[dict]:
    out = []
    for fn in sorted(os.listdir(std_dir)):
        if fn.endswith(".json") and not fn.endswith("-wire.json"):
            d = json.load(open(os.path.join(std_dir, fn), encoding="utf-8"))
            out.append({"id": d["id"], "name": d["name"], "file": fn})
    return out


def _file_for(std_id: str, std_dir: str) -> str:
    for fn in os.listdir(std_dir):
        if fn.endswith(".json"):
            d = json.load(open(os.path.join(std_dir, fn), encoding="utf-8"))
            if d.get("id") == std_id:
                return os.path.join(std_dir, fn)
    raise KeyError("unknown standard '%s'" % std_id)


def key_of(cat: str, fkey: str) -> str:
    return f"{cat}:{fkey}"


class StandardSet:
    def __init__(self, data: dict, class_id: str = "", overrides: Optional[Dict[str, dict]] = None, file_hash: str = "", file: str = ""):
        self.data = data
        self.id = data["id"]
        self.name = data["name"]
        self.version = data.get("version", "")
        self.document = data.get("document", "")
        self.status_note = data.get("status_note", "")
        self.class_note = data.get("class_note", "")
        self.classes = data.get("classes", [{"id": "default", "name": "Default"}])
        self.class_id = class_id or data.get("default_class", self.classes[0]["id"])
        self.overrides: Dict[str, dict] = copy.deepcopy(overrides or {})
        self.file_hash = file_hash or hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        self.file = file

    # ---- constructors
    @staticmethod
    def load(std_id: str = DEFAULT_STANDARD, class_id: str = "", overrides: Optional[dict] = None, std_dir: str = STD_DIR) -> "StandardSet":
        path = _file_for(std_id, std_dir)
        raw = open(path, "rb").read()
        return StandardSet(json.loads(raw.decode("utf-8")), class_id, overrides, hashlib.sha256(raw).hexdigest(), path)

    @staticmethod
    def from_project_block(block: dict, std_dir: str = STD_DIR) -> Tuple["StandardSet", List[str]]:
        """Re-apply exactly the stored snapshot; return warnings if the factor file on disk differs."""
        warns = []
        if block.get("snapshot"):
            s = StandardSet(block["snapshot"], block.get("class", ""), block.get("overrides"), block.get("file_hash", ""))
            try:
                disk = StandardSet.load(block["id"], std_dir=std_dir)
                if block.get("file_hash") and disk.file_hash != block["file_hash"]:
                    warns.append(f"Factor file for '{block['id']}' changed on disk since this project was saved; using the project's stored snapshot "
                                 f"(stored hash {block['file_hash'][:12]}, disk hash {disk.file_hash[:12]}).")
            except Exception:
                pass
            return s, warns
        return StandardSet.load(block.get("id", DEFAULT_STANDARD), block.get("class", ""), block.get("overrides"), std_dir), warns

    def to_project_block(self) -> dict:
        return {"id": self.id, "name": self.name, "class": self.class_id, "version": self.version, "file_hash": self.file_hash,
                "overrides": copy.deepcopy(self.overrides), "snapshot": copy.deepcopy(self.data)}

    # ---- lookup
    def categories(self) -> Dict[str, dict]:
        return self.data["categories"]

    def class_name(self) -> str:
        for c in self.classes:
            if c["id"] == self.class_id:
                return c["name"]
        return self.class_id

    def base_entry(self, cat: str, fkey: str) -> Optional[dict]:
        for f in self.data["categories"].get(cat, {}).get("factors", []):
            if f["key"] == fkey:
                return f
        return None

    def effective(self, cat: str, fkey: str) -> Optional[dict]:
        """Entry with class-specific and override values applied + flags."""
        b = self.base_entry(cat, fkey)
        if b is None:
            return None
        e = copy.deepcopy(b)
        bc = (b.get("by_class") or {}).get(self.class_id)
        if bc:
            e.update(bc)
        e["default_factor"] = e.get("factor")
        e["default_values"] = {k: (e.get("curve", {}).get(k) if k in ("t1", "t2") else e.get(k)) for k in OVERRIDABLE}
        e["overridden"] = False
        e["override_values"] = {}
        ov = self.overrides.get(key_of(cat, fkey))
        if ov:
            for k, v in ov.items():
                if k in ("t1", "t2"):
                    e.setdefault("curve", {})[k] = v
                else:
                    e[k] = v
                e["override_values"][k] = v
            e["overridden"] = bool(ov)
            e["verify"] = False if e.get("factor") is not None else e.get("verify", True)
        return e

    def select(self, cat: str, param: str, ta: Optional[float]) -> Tuple[Optional[dict], str]:
        cand = [self.effective(cat, f["key"]) for f in self.data["categories"].get(cat, {}).get("factors", []) if f["param"] == param]
        cand = [c for c in cand if c]
        if not cand:
            return None, ""
        if len(cand) == 1:
            return cand[0], ""
        if ta is not None:
            for c in cand:
                r = c.get("ta_range")
                if r and r[0] <= ta <= r[1]:
                    return c, ""
        usable = [c for c in cand if c.get("factor") is not None]
        if not usable:
            return cand[0], ""
        return min(usable, key=lambda c: c["factor"]), "ambient not inside any sourced temperature band - most conservative factor used [VERIFY]"

    # ---- overrides
    def set_override(self, cat: str, fkey: str, field: str, value: Optional[float]) -> None:
        if field not in OVERRIDABLE:
            raise ValueError("cannot override " + field)
        k = key_of(cat, fkey)
        if value is None:
            self.overrides.get(k, {}).pop(field, None)
            if k in self.overrides and not self.overrides[k]:
                del self.overrides[k]
            return
        self.overrides.setdefault(k, {})[field] = float(value)

    def reset(self, cat: Optional[str] = None, fkey: Optional[str] = None) -> None:
        if cat is None:
            self.overrides.clear()
        elif fkey is None:
            for k in [k for k in self.overrides if k.startswith(cat + ":")]:
                del self.overrides[k]
        else:
            self.overrides.pop(key_of(cat, fkey), None)

    def all_rows(self) -> List[dict]:
        rows = []
        for cat, c in self.data["categories"].items():
            for f in c["factors"]:
                e = self.effective(cat, f["key"])
                e["category"], e["category_name"] = cat, c["name"]
                rows.append(e)
        return rows

    def override_summary(self) -> List[str]:
        out = []
        for k, v in sorted(self.overrides.items()):
            cat, fk = k.split(":", 1)
            d = self.base_entry(cat, fk) or {}
            out.append(f"{k}: " + ", ".join(f"{a}={b:g} (standard {self._dflt(d, a)})" for a, b in sorted(v.items())))
        return out

    @staticmethod
    def _dflt(entry: dict, field: str) -> str:
        v = entry.get("curve", {}).get(field) if field in ("t1", "t2") else entry.get(field)
        return "n/a" if v is None else f"{v:g}"


def allowable(entry: dict, rated: float, ta: Optional[float]) -> Tuple[Optional[float], str]:
    """Allowed applied value for a rating, per factor entry. Mirrors the verified Flux Academy derate()."""
    f = entry.get("factor")
    if f is None:
        return None, "no factor"
    if entry.get("minus") is not None:
        return rated - entry["minus"] * (1 if entry.get("param") == "hotspot" else 1), "rated - %g" % entry["minus"]
    if entry.get("tj_cap") is not None:
        a = min(f * rated, entry["tj_cap"], rated - 40)
        return a, f"min({f:g}*Tjmax, {entry['tj_cap']:g} C, Tjmax-40)"
    cv = entry.get("curve")
    if cv and ta is not None and cv.get("t1") is not None and cv.get("t2") is not None:
        t1, t2 = cv["t1"], cv["t2"]
        if ta <= t1:
            return f * rated, f"{f:g} x rated (Ta<=T1={t1:g})"
        if ta >= t2:
            return 0.0, f"Ta>=T2={t2:g}: no power allowed"
        return f * rated * (t2 - ta) / (t2 - t1), f"{f:g} x rated x (T2-Ta)/(T2-T1), T1={t1:g}, T2={t2:g}"
    return f * rated, f"{f:g} x rated"
