"""Triple-E (EEE) parts compliance checker. A compliance LOOKUP against the user's locally curated APL/AVL - not a parts selector.
Result depends on the completeness of that database. No network access."""
from __future__ import annotations
import hashlib, json, os, re
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple
from ..model import BomLine
from ..parser.bom_parser import classify
from ..partsdb.apl import norm_mfr
from ..partsdb.db import PartsDB
from ..partsdb.mpn_match import MatchIndex, normalize_mpn

REQ_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "eee_requirements.json")

# reason codes
R_OK = "OK"
R_NO_MPN = "NO_MPN"
R_NOT_ON_APL = "NOT_ON_APL"
R_NOT_APPROVED = "APL_NOT_APPROVED"
R_LOWCONF = "MATCH_UNCONFIRMED"
R_GUESSED = "MPN_GUESSED"
R_APL_EMPTY = "APL_EMPTY"
R_SCREEN_LOW = "SCREENING_INSUFFICIENT"
R_SCREEN_UNKNOWN = "SCREENING_UNRECOGNIZED"
R_SCREEN_MISSING = "SCREENING_MISSING"
R_MFR_NOT = "MFR_NOT_APPROVED"
R_MFR_MISSING = "MFR_MISSING"
R_AVL_EMPTY = "AVL_EMPTY"
R_NO_RAD = "NO_RADIATION_DATA"
R_TID_LOW = "TID_BELOW_REQUIREMENT"
R_SEL_LOW = "SEL_BELOW_REQUIREMENT"
R_ELDRS = "ELDRS_SENSITIVE"
R_RAD_NOT_REQ = "RAD_NOT_REQUIRED"
R_RAD_PROFILE = "RAD_PROFILE_MISSING"
R_UPSTREAM = "NOT_CHECKED_UPSTREAM"

REASON_TEXT = {
    R_NO_MPN: "no MPN in BOM line", R_NOT_ON_APL: "not on approved parts list", R_NOT_APPROVED: "on APL but approved flag is No",
    R_LOWCONF: "only a low-confidence MPN match - needs your confirmation", R_GUESSED: "MPN was extracted from free text - confirm it",
    R_APL_EMPTY: "no approved parts list imported", R_SCREEN_LOW: "insufficient screening level", R_SCREEN_UNKNOWN: "screening level text not recognised (add alias in requirements file)",
    R_SCREEN_MISSING: "APL record has no screening level", R_MFR_NOT: "manufacturer not on approved vendor list", R_MFR_MISSING: "no manufacturer given",
    R_AVL_EMPTY: "no approved vendor list imported", R_NO_RAD: "no radiation data", R_TID_LOW: "TID below requirement x RDM", R_SEL_LOW: "SEL threshold below required LET",
    R_ELDRS: "ELDRS-sensitive part", R_RAD_NOT_REQ: "radiation not required for this profile/category", R_RAD_PROFILE: "mission radiation requirement not entered",
    R_UPSTREAM: "cannot check - no confirmed APL record", R_OK: "",
}


class Requirements:
    def __init__(self, path: str = REQ_PATH, override: Optional[dict] = None):
        raw = open(path, "rb").read()
        self.data = json.loads(raw.decode("utf-8"))
        self.file_hash = hashlib.sha256(raw).hexdigest()
        self.path = path
        self.override = override or {}
        self.aliases = {k: v for k, v in self.data["screening_aliases"].items() if not k.startswith("_")}
        self.aliases.update({self._key(k): v for k, v in (self.override.get("screening_aliases") or {}).items()})

    @staticmethod
    def _key(s: str) -> str:
        return re.sub(r"[^A-Z0-9\-]", "", s.upper())

    def version(self) -> str:
        return self.data.get("version", "")

    def profiles(self) -> Dict[str, dict]:
        return self.data["profiles"]

    def rank_of(self, text: str) -> Optional[int]:
        t = self._key(text)
        if t in self.aliases:
            return self.aliases[t]
        t2 = t.replace("-", "")
        for k, v in self.aliases.items():
            if k.replace("-", "") == t2:
                return v
        return None

    def rank_name(self, r: int) -> str:
        return self.data.get("rank_names", {}).get(str(r), str(r))

    def category(self, apl_cat: str, bom_cat: str, desc: str = "") -> str:
        text = f"{apl_cat} {bom_cat}".lower()
        kw = self.data["category_keywords"]
        for cat, words in kw.items():
            if any(re.search(r"\b" + re.escape(w) + r"s?\b", text) for w in words):
                return cat
        if bom_cat == "ic": return "microcircuit"
        return bom_cat or "unknown"

    def required_rank(self, profile_id: str, category: str) -> Tuple[int, bool]:
        p = self.profiles()[profile_id]
        ov = (self.override.get("profiles") or {}).get(profile_id, {})
        cats = dict(p.get("categories", {})); cats.update(ov.get("categories", {}))
        if category in cats:
            return int(cats[category]), True
        return int(ov.get("default_min_rank", p["default_min_rank"])), "default_min_rank" in ov

    def rad_required(self, profile_id: str, category: str) -> bool:
        p = self.profiles()[profile_id]
        ov = (self.override.get("profiles") or {}).get(profile_id, {})
        if not ov.get("rad_required", p.get("rad_required", False)):
            return False
        if category in self.data.get("rad_exempt_categories", []):
            return False
        return category in self.data.get("rad_required_categories", [])


@dataclass
class CheckResult:
    status: str = "NOT-CHECKED"          # PASS | FAIL | NOT-CHECKED | N/A
    code: str = ""
    text: str = ""


@dataclass
class EeeLine:
    key: str
    line_no: int
    refdes: List[str]
    quantity: int
    mpn: str
    manufacturer: str
    description: str
    category: str = ""
    apl_mpn: str = ""
    apl_manufacturer: str = ""
    match_level: str = ""
    candidate: str = ""                 # low-confidence candidate awaiting confirmation
    screening: str = ""
    required_level: str = ""
    checks: Dict[str, CheckResult] = field(default_factory=dict)      # apl, screening, avl, rad, alternates
    status: str = "NOT-CHECKED"         # COMPLIANT | NON-COMPLIANT | NOT-CHECKED | WAIVED
    underlying: str = ""                # status before the waiver was applied
    reasons: List[Tuple[str, str]] = field(default_factory=list)
    alternates: List[dict] = field(default_factory=list)
    waiver: Dict[str, str] = field(default_factory=dict)
    is_example: bool = False
    notes: List[str] = field(default_factory=list)


def line_key(bl: BomLine) -> str:
    return f"{bl.line_no}|{normalize_mpn(bl.mpn) or ','.join(bl.refdes)}"


class TripleEEngine:
    def __init__(self, db: PartsDB, requirements: Optional[Requirements] = None, profile: str = "class1_flight",
                 rad_profile: Optional[dict] = None, confirmed_matches: Optional[Dict[str, str]] = None,
                 waivers: Optional[Dict[str, dict]] = None):
        self.db = db
        self.req = requirements or Requirements()
        self.profile = profile
        self.rad = rad_profile or {}
        self.confirmed = confirmed_matches or {}
        self.waivers = waivers or {}
        self.apl_rows = [dict(r) for r in db.con.execute("SELECT * FROM apl")]
        self.avl_rows = [dict(r) for r in db.con.execute("SELECT * FROM avl")]
        self.index = MatchIndex(use_tokens=False)
        for r in self.apl_rows:
            self.index.add(r["mpn"], r)
        self.fff = {}
        for r in db.con.execute("SELECT * FROM fff_equiv"):
            self.fff.setdefault(r["group_id"], []).append(dict(r))

    # ---------------------------------------------------------------- matching
    def _pick_row(self, rows: List[dict], mfr: str) -> Tuple[dict, str]:
        if len(rows) == 1:
            return rows[0], ""
        nm = norm_mfr(mfr)
        same = [r for r in rows if nm and norm_mfr(r["manufacturer"]) == nm]
        if same:
            return same[0], ""
        appr = [r for r in rows if r["approved"]]
        return (appr or rows)[0], f"{len(rows)} APL records for this MPN with different manufacturers - first approved one used"

    def lookup(self, bl: BomLine) -> Tuple[Optional[dict], str, str, str]:
        """returns (apl row, level, candidate_text_if_unconfirmed, note)"""
        ms = self.index.lookup(bl.mpn)
        if not ms:
            return None, "", "", ""
        best = ms[0]
        rows = [m.payload for m in ms if m.name == best.name and m.level == best.level]
        row, note = self._pick_row(rows, bl.manufacturer)
        key = normalize_mpn(bl.mpn)
        confirmed = self.confirmed.get(key)
        if best.needs_confirmation or bl.mpn_guessed:
            if confirmed and normalize_mpn(confirmed) == normalize_mpn(row["mpn"]):
                return row, best.level + "+confirmed", "", note
            return None, best.level, row["mpn"], note
        return row, best.level, "", note

    # ---------------------------------------------------------------- checks
    def evaluate(self, bom: List[BomLine]) -> List[EeeLine]:
        out = []
        avl_norm = {norm_mfr(r["manufacturer"]): r for r in self.avl_rows}
        for bl in bom:
            cat0 = classify(bl.refdes[0], bl.type, bl.description) if bl.refdes else classify("", bl.type, bl.description)
            L = EeeLine(line_key(bl), bl.line_no, list(bl.refdes), bl.quantity, bl.mpn, bl.manufacturer, bl.description or bl.comment or bl.value)
            L.category = self.req.category("", cat0)
            row = None
            # 1. APL
            if not bl.mpn:
                L.checks["apl"] = CheckResult("NOT-CHECKED", R_NO_MPN, REASON_TEXT[R_NO_MPN])
            elif not self.apl_rows:
                L.checks["apl"] = CheckResult("NOT-CHECKED", R_APL_EMPTY, REASON_TEXT[R_APL_EMPTY])
            else:
                row, level, cand, note = self.lookup(bl)
                if note: L.notes.append(note)
                if row is None and cand:
                    L.candidate, L.match_level = cand, level
                    code = R_GUESSED if bl.mpn_guessed and level in ("exact", "normalized") else R_LOWCONF
                    L.checks["apl"] = CheckResult("NOT-CHECKED", code, f"{REASON_TEXT[code]} (candidate '{cand}', {level} match)")
                elif row is None:
                    L.checks["apl"] = CheckResult("FAIL", R_NOT_ON_APL, REASON_TEXT[R_NOT_ON_APL])
                elif not row["approved"]:
                    L.apl_mpn = row["mpn"]
                    L.checks["apl"] = CheckResult("FAIL", R_NOT_APPROVED, REASON_TEXT[R_NOT_APPROVED])
                else:
                    L.apl_mpn, L.match_level = row["mpn"], level
                    L.checks["apl"] = CheckResult("PASS", R_OK, f"on APL as '{row['mpn']}' ({level} match)" + (f"; {row['approval_doc']}" if row["approval_doc"] else ""))
                if row is not None:
                    L.apl_manufacturer, L.screening, L.is_example = row["manufacturer"], row["screening_level"], bool(row["is_example"])
                    L.category = self.req.category(row["category"], cat0)
            have_rec = row is not None and L.checks["apl"].status in ("PASS", "FAIL") and L.apl_mpn != ""
            # 2. screening
            req_rank, _ov = self.req.required_rank(self.profile, L.category)
            L.required_level = self.req.rank_name(req_rank)
            if not have_rec:
                L.checks["screening"] = CheckResult("NOT-CHECKED", R_UPSTREAM, REASON_TEXT[R_UPSTREAM] if L.checks["apl"].code != R_NOT_ON_APL else "not on APL - no screening record")
            elif req_rank <= 1:
                L.checks["screening"] = CheckResult("PASS", R_OK, f"profile requires only '{L.required_level}'")
            elif not row["screening_level"]:
                L.checks["screening"] = CheckResult("FAIL", R_SCREEN_MISSING, REASON_TEXT[R_SCREEN_MISSING])
            else:
                rk = self.req.rank_of(row["screening_level"])
                if rk is None:
                    L.checks["screening"] = CheckResult("NOT-CHECKED", R_SCREEN_UNKNOWN, f"{REASON_TEXT[R_SCREEN_UNKNOWN]}: '{row['screening_level']}'")
                elif rk >= req_rank:
                    L.checks["screening"] = CheckResult("PASS", R_OK, f"'{row['screening_level']}' meets '{L.required_level}'")
                else:
                    L.checks["screening"] = CheckResult("FAIL", R_SCREEN_LOW, f"{REASON_TEXT[R_SCREEN_LOW]}: has '{row['screening_level']}', requires '{L.required_level}'")
            # 3. vendor
            mfr = bl.manufacturer
            if not self.avl_rows:
                L.checks["avl"] = CheckResult("NOT-CHECKED", R_AVL_EMPTY, REASON_TEXT[R_AVL_EMPTY])
            elif not mfr:
                hint = f" (the APL record lists '{row['manufacturer']}' - enter the BOM manufacturer to check it)" if row is not None and row["manufacturer"] else ""
                L.checks["avl"] = CheckResult("NOT-CHECKED", R_MFR_MISSING, REASON_TEXT[R_MFR_MISSING] + hint)
            else:
                nm = norm_mfr(mfr)
                hit = avl_norm.get(nm) or next((v for k, v in avl_norm.items() if k and len(k) >= 5 and (k in nm or nm in k)), None)
                if hit and hit["approved"]:
                    L.checks["avl"] = CheckResult("PASS", R_OK, f"'{mfr}' on AVL" + (f" (CAGE {hit['cage']})" if hit["cage"] else ""))
                elif hit:
                    L.checks["avl"] = CheckResult("FAIL", R_MFR_NOT, f"'{mfr}' is on the vendor list but marked not approved")
                else:
                    L.checks["avl"] = CheckResult("FAIL", R_MFR_NOT, f"{REASON_TEXT[R_MFR_NOT]}: '{mfr}'")
            # 4. radiation
            L.checks["rad"] = self._rad_check(L, row if have_rec else None)
            # overall + alternates
            L.status, L.reasons = self._overall(L)
            if L.status == "COMPLIANT":
                L.checks["alternates"] = CheckResult("N/A", "", "line compliant - no alternate needed")
            else:
                L.alternates = self._alternates(bl, L, row)
                if L.alternates:
                    L.checks["alternates"] = CheckResult("PASS", "", "alternate(s) from local DB: " + ", ".join(a["mpn"] for a in L.alternates) + " (engineer decides)")
                elif any(c.status == "FAIL" for k, c in L.checks.items() if k != "alternates"):
                    L.checks["alternates"] = CheckResult("FAIL", "", "no FFF-equivalent approved alternate found in the local DB")
                else:
                    L.checks["alternates"] = CheckResult("NOT-CHECKED", "", "not evaluated until the line is checkable")
            # waiver
            w = self.waivers.get(L.key)
            if w and w.get("id") and L.status in ("NON-COMPLIANT", "NOT-CHECKED"):
                L.waiver, L.underlying, L.status = dict(w), L.status, "WAIVED"
            out.append(L)
        return out

    def _rad_check(self, L: EeeLine, row: Optional[dict]) -> CheckResult:
        prof = self.profile
        if not self.req.rad_required(prof, L.category):
            return CheckResult("PASS", R_RAD_NOT_REQ, REASON_TEXT[R_RAD_NOT_REQ] + f" ({L.category}, profile '{prof}')")
        r = self.rad
        if row is None:
            return CheckResult("NOT-CHECKED", R_UPSTREAM, "not on APL / unconfirmed - no radiation record" if L.checks["apl"].code == R_NOT_ON_APL else REASON_TEXT[R_UPSTREAM])
        tid_req, rdm, sel_req = r.get("tid_req_krad"), r.get("rdm", 1.0), r.get("sel_let_min")
        if tid_req is None and sel_req is None and not r.get("seu_required"):
            return CheckResult("NOT-CHECKED", R_RAD_PROFILE, REASON_TEXT[R_RAD_PROFILE] + " (enter TID / SEL / SEU requirements in the Mission profile)")
        fails, nodata = [], []
        notes = []
        if tid_req is not None:
            need = tid_req * (rdm or 1.0)
            if row["tid_krad"] is None: nodata.append("TID")
            elif row["tid_krad"] < need: fails.append((R_TID_LOW, f"TID {row['tid_krad']:g} krad(Si) < {tid_req:g} x RDM {rdm:g} = {need:g}"))
            else: notes.append(f"TID {row['tid_krad']:g} >= {need:g}")
        if sel_req is not None and L.category in self.req.data.get("sel_categories", ["microcircuit"]):
            if row["sel_let"] is None: nodata.append("SEL")
            elif row["sel_let"] < sel_req: fails.append((R_SEL_LOW, f"SEL LET threshold {row['sel_let']:g} < required {sel_req:g}"))
            else: notes.append("SEL ok")
        if r.get("seu_required"):
            if not (row["seu_ref"] or row["set_ref"]): nodata.append("SEU/SET")
            else: notes.append(f"SEU/SET ref {row['seu_ref'] or row['set_ref']}")
        if r.get("eldrs_reject") and str(row["eldrs"]).strip().lower() in ("y", "yes", "true", "1", "sensitive"):
            fails.append((R_ELDRS, "ELDRS-sensitive (profile rejects without LDR data)"))
        if nodata:
            return CheckResult("FAIL", R_NO_RAD, f"{REASON_TEXT[R_NO_RAD]}: missing {', '.join(nodata)}" + ("; " + "; ".join(t for _, t in fails) if fails else ""))
        if fails:
            return CheckResult("FAIL", fails[0][0], "; ".join(t for _, t in fails))
        return CheckResult("PASS", R_OK, "; ".join(notes) or "radiation requirement met")

    def _overall(self, L: EeeLine) -> Tuple[str, List[Tuple[str, str]]]:
        fails, ncs = [], []
        for k in ("apl", "screening", "avl", "rad"):
            c = L.checks[k]
            if c.status == "FAIL": fails.append((c.code, c.text))
            elif c.status == "NOT-CHECKED": ncs.append((c.code, c.text))
        if fails: return "NON-COMPLIANT", fails
        if ncs: return "NOT-CHECKED", ncs
        return "COMPLIANT", []

    def _alternates(self, bl: BomLine, L: EeeLine, row: Optional[dict]) -> List[dict]:
        names = set()
        groups = set()
        keyn = normalize_mpn(L.apl_mpn or bl.mpn)
        cand_n = {keyn} | set(__import__("fluxderate.partsdb.mpn_match", fromlist=["strip_suffixes"]).strip_suffixes(bl.mpn))
        if row and row["group_id"]:
            groups.add(row["group_id"])
        for g, items in self.fff.items():
            if any(i["mpn_norm"] in cand_n for i in items):
                groups.add(g)
        for g in groups:
            for i in self.fff.get(g, []):
                names.add(i["mpn_norm"])
            for r in self.apl_rows:
                if r["group_id"] == g:
                    names.add(r["mpn_norm"])
        if row and row["substitutes"]:
            for s in re.split(r"[;,|]", row["substitutes"]):
                if s.strip(): names.add(normalize_mpn(s))
        names -= cand_n
        res = []
        for r in self.apl_rows:
            if r["mpn_norm"] in names and r["approved"]:
                tmp = EeeLine("alt", 0, [], 1, r["mpn"], r["manufacturer"], "")
                tmp.category = self.req.category(r["category"], L.category)
                rk = self.req.rank_of(r["screening_level"]) if r["screening_level"] else None
                req_rank, _ = self.req.required_rank(self.profile, tmp.category)
                if rk is None or rk < req_rank:
                    continue
                rc = self._rad_check(tmp, r)
                if rc.status == "FAIL":
                    continue
                if self.avl_rows and not any(norm_mfr(a["manufacturer"]) == norm_mfr(r["manufacturer"]) and a["approved"] for a in self.avl_rows):
                    continue
                res.append({"mpn": r["mpn"], "manufacturer": r["manufacturer"], "screening": r["screening_level"], "doc": r["approval_doc"], "example": bool(r["is_example"])})
        return res


def summarize(lines: List[EeeLine]) -> dict:
    s = {"lines": len(lines), "COMPLIANT": 0, "NON-COMPLIANT": 0, "NOT-CHECKED": 0, "WAIVED": 0}
    mp: Dict[str, str] = {}
    s["no_mpn_lines"] = sum(1 for L in lines if not L.mpn)
    order = {"NON-COMPLIANT": 0, "NOT-CHECKED": 1, "WAIVED": 2, "COMPLIANT": 3}
    for L in lines:
        s[L.status] += 1
        k = normalize_mpn(L.mpn)
        if not k:
            continue
        if k not in mp or order[L.status] < order[mp[k]]:
            mp[k] = L.status
    s["unique_mpns"] = len(mp)
    for st in ("COMPLIANT", "NON-COMPLIANT", "NOT-CHECKED", "WAIVED"):
        s["mpn_" + st] = sum(1 for v in mp.values() if v == st)
    return s


def group_by_failure(lines: List[EeeLine]) -> Dict[str, List[EeeLine]]:
    g: Dict[str, List[EeeLine]] = {}
    for L in lines:
        src = L.reasons if L.status in ("NON-COMPLIANT", "NOT-CHECKED") else ([(c, t) for c, t in _underlying_reasons(L)] if L.status == "WAIVED" else [])
        for code, _t in src:
            g.setdefault(code, []).append(L)
    return g


def _underlying_reasons(L: EeeLine):
    out = []
    for k in ("apl", "screening", "avl", "rad"):
        c = L.checks[k]
        if c.status in ("FAIL", "NOT-CHECKED"):
            out.append((c.code, c.text))
    return out


def refdes_status(lines: List[EeeLine]) -> Dict[str, str]:
    m = {}
    for L in lines:
        for rd in L.refdes:
            m[rd] = L.status
    return m
