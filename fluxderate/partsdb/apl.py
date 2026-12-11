"""Import the locally curated triple-E approved parts list (APL), approved vendor list (AVL) and FFF-equivalence groups
from CSV / Excel exports into the SQLite parts DB. See README 'APL import schema'."""
from __future__ import annotations
import csv, io, os, re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from .db import PartsDB, now
from .mpn_match import normalize_mpn
from ..parser.bom_parser import read_table
from ..project import sha256_file

APL_COLS = {
    "mpn": ["mpn", "part number", "manufacturer part number", "part no", "pn"],
    "manufacturer": ["manufacturer", "mfr", "mfg", "vendor"],
    "category": ["category", "type", "part category", "class"],
    "screening_level": ["screening level", "screening", "screening level/grade", "grade", "level", "quality level", "screening_level"],
    "tid_krad": ["tid krad(si)", "tid krad", "tid", "tid (krad)", "tid_krad", "tid krad si", "tid krad (si)"],
    "sel_let": ["sel threshold let", "sel let", "sel", "sel_let", "sel threshold", "sel let threshold"],
    "seu_ref": ["seu data ref", "seu ref", "seu", "seu_ref", "seu data"],
    "set_ref": ["set data ref", "set ref", "set", "set_ref", "set data"],
    "eldrs": ["eldrs", "eldrs flag", "eldrs sensitive"],
    "approved": ["approved", "approved flag", "status"],
    "approved_date": ["approved date", "approval date", "approved_date", "date approved"],
    "approval_doc": ["approval document", "approval doc", "approval document ref", "approval_doc", "doc ref", "approval ref"],
    "group_id": ["fff group", "equivalence group", "group id", "group_id", "fff group id", "fff"],
    "substitutes": ["substitutes", "substitute mpns", "alternates", "fff substitutes", "equivalent mpns"],
    "notes": ["notes", "note", "comments", "remarks"],
}
AVL_COLS = {
    "manufacturer": ["manufacturer", "mfr", "vendor", "manufacturer name", "name"],
    "cage": ["cage", "cage code"],
    "approved": ["approved", "approved flag", "status"],
    "notes": ["notes", "note", "comments"],
}
FFF_COLS = {"group_id": ["group id", "group_id", "fff group", "equivalence group", "group"], "mpn": ["mpn", "part number"],
            "notes": ["notes", "note"]}


def _h(x: str) -> str:
    return re.sub(r"[\s_]+", " ", str(x or "").strip().lower())


def _colmap(headers: List[str], spec: Dict[str, List[str]]) -> Dict[str, int]:
    nh = [_h(h) for h in headers]
    out = {}
    for f, al in spec.items():
        for a in al:
            if _h(a) in nh:
                out[f] = nh.index(_h(a)); break
    return out


def parse_flag(s) -> Optional[bool]:
    t = str(s or "").strip().lower()
    if t in ("y", "yes", "1", "true", "approved", "x", "t"):
        return True
    if t in ("n", "no", "0", "false", "not approved", "rejected", "disapproved", "f"):
        return False
    return None


def parse_num(s) -> Optional[float]:
    t = str(s or "").strip().lower()
    if not t:
        return None
    if t in ("immune", "none observed", "no sel", "sel immune", "inf"):
        return float("inf")
    m = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", t.replace(",", ""))
    return float(m.group(0)) if m else None


def norm_mfr(s: str) -> str:
    t = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    t = re.sub(r"\b(inc|incorporated|corp|corporation|ltd|limited|llc|co|company|gmbh|plc|sa|ag)\b", " ", t)
    return re.sub(r"\s+", " ", t).strip()


@dataclass
class ImportReport:
    file: str
    kind: str
    loaded: int = 0
    rejected: int = 0
    rejects: List[Tuple[int, str]] = field(default_factory=list)
    is_example: bool = False
    file_hash: str = ""
    import_id: int = 0
    sheet: str = ""

    def text(self) -> str:
        s = f"{os.path.basename(self.file)}{' [' + self.sheet + ']' if self.sheet else ''} ({self.kind}): {self.loaded} loaded, {self.rejected} rejected"
        if self.is_example:
            s += "  [EXAMPLE DATA - NOT REAL APPROVALS]"
        for n, why in self.rejects[:20]:
            s += f"\n   row {n}: {why}"
        return s


def _detect_kind(headers: List[str], hint: str = "") -> str:
    hl = hint.lower()
    if "avl" in hl or "vendor" in hl:
        return "avl"
    if "fff" in hl or "equiv" in hl:
        return "fff"
    if "apl" in hl:
        return "apl"
    a, v, f = len(_colmap(headers, APL_COLS)), len(_colmap(headers, AVL_COLS)), len(_colmap(headers, FFF_COLS))
    cm = _colmap(headers, APL_COLS)
    if "mpn" in cm and ("screening_level" in cm or "approved" in cm or "tid_krad" in cm or a >= 4):
        return "apl"
    if "mpn" not in cm and "manufacturer" in _colmap(headers, AVL_COLS) and ("cage" in _colmap(headers, AVL_COLS) or "approved" in _colmap(headers, AVL_COLS)):
        return "avl"
    if "group_id" in _colmap(headers, FFF_COLS) and "mpn" in _colmap(headers, FFF_COLS):
        return "fff"
    return "apl" if "mpn" in cm else "unknown"


def import_rows(db: PartsDB, headers: List[str], rows: List[List[str]], file: str, kind: str = "auto", sheet: str = "",
                is_example: bool = False, file_hash: str = "") -> ImportReport:
    kind = _detect_kind(headers, sheet or os.path.basename(file)) if kind == "auto" else kind
    rep = ImportReport(file, kind, is_example=is_example, file_hash=file_hash, sheet=sheet)
    if kind == "unknown":
        rep.rejected = len(rows)
        rep.rejects.append((0, "could not recognise APL / AVL / FFF columns (need at least an MPN column for APL, Manufacturer for AVL)"))
        return rep
    spec = {"apl": APL_COLS, "avl": AVL_COLS, "fff": FFF_COLS}[kind]
    cm = _colmap(headers, spec)
    ex_col = next((i for i, h in enumerate(headers) if _h(h) == "example"), None)
    # replace earlier import of the same file/sheet
    old = [r["id"] for r in db.con.execute("SELECT id FROM imports WHERE file=? AND kind=? AND report=?", (file, kind, sheet))]
    for oid in old:
        for t in ("apl", "avl", "fff_equiv"):
            db.con.execute(f"DELETE FROM {t} WHERE import_id=?", (oid,))
        db.con.execute("DELETE FROM imports WHERE id=?", (oid,))
    cur = db.con.execute("INSERT INTO imports(kind,file,file_hash,imported_at,rows_loaded,rows_rejected,is_example,report) VALUES(?,?,?,?,?,?,?,?)",
                         (kind, file, file_hash, now(), 0, 0, 1 if is_example else 0, sheet))
    rep.import_id = cur.lastrowid
    for n, r in enumerate(rows, 2):
        g = lambda f: (r[cm[f]].strip() if f in cm and cm[f] < len(r) else "")
        ex = 1 if (is_example or (ex_col is not None and parse_flag(r[ex_col] if ex_col < len(r) else "") is True)) else 0
        if kind == "apl":
            if not g("mpn"):
                rep.rejected += 1; rep.rejects.append((n, "missing MPN")); continue
            ap = parse_flag(g("approved"))
            if g("approved") and ap is None:
                rep.rejected += 1; rep.rejects.append((n, f"unrecognised Approved flag '{g('approved')}' (use Y/N)")); continue
            if g("tid_krad") and parse_num(g("tid_krad")) is None:
                rep.rejected += 1; rep.rejects.append((n, f"TID value '{g('tid_krad')}' is not a number")); continue
            if g("sel_let") and parse_num(g("sel_let")) is None:
                rep.rejected += 1; rep.rejects.append((n, f"SEL LET value '{g('sel_let')}' is not a number")); continue
            db.con.execute("INSERT INTO apl(mpn,mpn_norm,manufacturer,category,screening_level,tid_krad,sel_let,seu_ref,set_ref,eldrs,approved,approved_date,"
                           "approval_doc,group_id,substitutes,notes,import_id,is_example) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (g("mpn"), normalize_mpn(g("mpn")), g("manufacturer"), g("category"), g("screening_level"), parse_num(g("tid_krad")),
                            parse_num(g("sel_let")), g("seu_ref"), g("set_ref"), g("eldrs"), 1 if ap in (True, None) else 0, g("approved_date"),
                            g("approval_doc"), g("group_id"), g("substitutes"), g("notes"), rep.import_id, ex))
        elif kind == "avl":
            if not g("manufacturer"):
                rep.rejected += 1; rep.rejects.append((n, "missing manufacturer")); continue
            ap = parse_flag(g("approved"))
            db.con.execute("INSERT INTO avl(manufacturer,manufacturer_norm,cage,approved,notes,import_id,is_example) VALUES(?,?,?,?,?,?,?)",
                           (g("manufacturer"), norm_mfr(g("manufacturer")), g("cage"), 1 if ap in (True, None) else 0, g("notes"), rep.import_id, ex))
        else:
            if not g("group_id") or not g("mpn"):
                rep.rejected += 1; rep.rejects.append((n, "FFF row needs group id and MPN")); continue
            db.con.execute("INSERT INTO fff_equiv(group_id,mpn,mpn_norm,notes,import_id) VALUES(?,?,?,?,?)",
                           (g("group_id"), g("mpn"), normalize_mpn(g("mpn")), g("notes"), rep.import_id))
        rep.loaded += 1
    db.con.execute("UPDATE imports SET rows_loaded=?, rows_rejected=?, report=? WHERE id=?", (rep.loaded, rep.rejected, sheet, rep.import_id))
    db.con.commit()
    return rep


def import_file(db: PartsDB, path: str, kind: str = "auto") -> List[ImportReport]:
    """CSV -> one table; xlsx -> every sheet (sheet name used as a kind hint: 'APL', 'AVL', 'FFF')."""
    reports = []
    h = sha256_file(path)
    ex = "example" in os.path.basename(path).lower()
    if path.lower().endswith((".xlsx", ".xlsm", ".xls")):
        try:
            import openpyxl
        except ImportError:
            raise RuntimeError("Importing .xlsx needs openpyxl (pip install openpyxl) - or export the sheet to CSV.")
        if path.lower().endswith(".xlsx") or path.lower().endswith(".xlsm"):
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            names = list(wb.sheetnames)
        else:
            names = [None]
        for sn in names:
            hdr, rows = read_table(path, sn)
            if hdr:
                reports.append(import_rows(db, hdr, rows, path, kind, sheet=sn or "", is_example=ex, file_hash=h))
    else:
        hdr, rows = read_table(path)
        if hdr:
            reports.append(import_rows(db, hdr, rows, path, kind, is_example=ex, file_hash=h))
    return reports


def import_path(db: PartsDB, path: str) -> List[ImportReport]:
    """File or folder (non-recursive + one level) of APL/AVL/FFF exports."""
    reps: List[ImportReport] = []
    if os.path.isdir(path):
        for fn in sorted(os.listdir(path)):
            if fn.lower().endswith((".csv", ".xlsx", ".xlsm")) and not fn.startswith("~$"):
                reps += import_file(db, os.path.join(path, fn))
    elif os.path.isfile(path):
        reps += import_file(db, path)
    return reps


def apl_sources(db: PartsDB) -> List[dict]:
    return [dict(r) for r in db.con.execute("SELECT * FROM imports ORDER BY id")]
