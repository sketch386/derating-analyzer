"""SQLite parts DB: single source of truth for MPN -> parameters (+ source, datasheet cache, confirmation)
and for the EEE approved-parts list (APL/AVL) tables. Stdlib sqlite3 only."""
from __future__ import annotations
import csv, datetime as _dt, io, json, os, sqlite3
from typing import Dict, Iterable, List, Optional
from .mpn_match import normalize_mpn
from .params import PARAMS, VERIFY_TAGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS parts(
  mpn_norm TEXT PRIMARY KEY, mpn TEXT, manufacturer TEXT DEFAULT '', category TEXT DEFAULT '', description TEXT DEFAULT '',
  pdf_path TEXT DEFAULT '', pdf_hash TEXT DEFAULT '', pdf_mtime REAL DEFAULT 0, pdf_size INTEGER DEFAULT 0,
  parsed_date TEXT DEFAULT '', parse_status TEXT DEFAULT '', parse_note TEXT DEFAULT '', created TEXT);
CREATE TABLE IF NOT EXISTS param_values(
  id INTEGER PRIMARY KEY AUTOINCREMENT, mpn_norm TEXT NOT NULL, param TEXT NOT NULL, value REAL, unit TEXT DEFAULT '',
  source TEXT NOT NULL, confidence TEXT DEFAULT '', page INTEGER, snippet TEXT DEFAULT '', note TEXT DEFAULT '',
  confirmed INTEGER DEFAULT 0, confirmed_by TEXT DEFAULT '', confirmed_at TEXT DEFAULT '', entered_at TEXT,
  UNIQUE(mpn_norm, param, source));
CREATE INDEX IF NOT EXISTS ix_pv_mpn ON param_values(mpn_norm);
CREATE TABLE IF NOT EXISTS imports(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, file TEXT, file_hash TEXT, imported_at TEXT, rows_loaded INTEGER, rows_rejected INTEGER,
  is_example INTEGER DEFAULT 0, report TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS apl(
  id INTEGER PRIMARY KEY AUTOINCREMENT, mpn TEXT, mpn_norm TEXT, manufacturer TEXT DEFAULT '', category TEXT DEFAULT '',
  screening_level TEXT DEFAULT '', tid_krad REAL, sel_let REAL, seu_ref TEXT DEFAULT '', set_ref TEXT DEFAULT '', eldrs TEXT DEFAULT '',
  approved INTEGER DEFAULT 1, approved_date TEXT DEFAULT '', approval_doc TEXT DEFAULT '', group_id TEXT DEFAULT '', substitutes TEXT DEFAULT '',
  notes TEXT DEFAULT '', import_id INTEGER, is_example INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_apl_norm ON apl(mpn_norm);
CREATE TABLE IF NOT EXISTS avl(
  id INTEGER PRIMARY KEY AUTOINCREMENT, manufacturer TEXT, manufacturer_norm TEXT, cage TEXT DEFAULT '', approved INTEGER DEFAULT 1,
  notes TEXT DEFAULT '', import_id INTEGER, is_example INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS fff_equiv(
  id INTEGER PRIMARY KEY AUTOINCREMENT, group_id TEXT, mpn TEXT, mpn_norm TEXT, notes TEXT DEFAULT '', import_id INTEGER);
"""


def now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


class PartsDB:
    def __init__(self, path: str = ":memory:", load_seed: bool = True):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        self.con.commit()
        if load_seed:
            self.ensure_seed()

    def close(self):
        self.con.close()

    # ---- parts ----
    def upsert_part(self, mpn: str, manufacturer: str = "", category: str = "", description: str = "") -> str:
        n = normalize_mpn(mpn)
        if not n:
            raise ValueError("empty MPN")
        cur = self.con.execute("SELECT mpn_norm FROM parts WHERE mpn_norm=?", (n,)).fetchone()
        if cur:
            self.con.execute("UPDATE parts SET manufacturer=COALESCE(NULLIF(?,''),manufacturer), category=COALESCE(NULLIF(?,''),category), "
                             "description=COALESCE(NULLIF(?,''),description) WHERE mpn_norm=?", (manufacturer, category, description, n))
        else:
            self.con.execute("INSERT INTO parts(mpn_norm,mpn,manufacturer,category,description,created) VALUES(?,?,?,?,?,?)",
                             (n, mpn, manufacturer, category, description, now()))
        self.con.commit()
        return n

    def get_part(self, mpn: str) -> Optional[dict]:
        r = self.con.execute("SELECT * FROM parts WHERE mpn_norm=?", (normalize_mpn(mpn),)).fetchone()
        return dict(r) if r else None

    def all_parts(self) -> List[dict]:
        return [dict(r) for r in self.con.execute("SELECT * FROM parts ORDER BY mpn")]

    def set_param(self, mpn: str, param: str, value: Optional[float], source: str, unit: str = "", confidence: str = "",
                  page: Optional[int] = None, snippet: str = "", note: str = "", confirmed: Optional[bool] = None,
                  confirmed_by: str = "") -> None:
        n = self.upsert_part(mpn)
        if not unit:
            unit = PARAMS.get(param, ("", ""))[0]
        if confirmed is None:
            confirmed = source != "parsed_datasheet"          # parsed values need an explicit confirmation
        self.con.execute(
            "INSERT INTO param_values(mpn_norm,param,value,unit,source,confidence,page,snippet,note,confirmed,confirmed_by,confirmed_at,entered_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(mpn_norm,param,source) DO UPDATE SET value=excluded.value, unit=excluded.unit, "
            "confidence=excluded.confidence, page=excluded.page, snippet=excluded.snippet, note=excluded.note, confirmed=excluded.confirmed, "
            "confirmed_by=excluded.confirmed_by, confirmed_at=excluded.confirmed_at, entered_at=excluded.entered_at",
            (n, param, value, unit, source, confidence, page, snippet, note, 1 if confirmed else 0, confirmed_by,
             now() if confirmed else "", now()))
        self.con.commit()

    def get_params(self, mpn: str) -> List[dict]:
        return [dict(r) for r in self.con.execute("SELECT * FROM param_values WHERE mpn_norm=? ORDER BY param, source", (normalize_mpn(mpn),))]

    def delete_params(self, mpn: str, source: str) -> None:
        self.con.execute("DELETE FROM param_values WHERE mpn_norm=? AND source=?", (normalize_mpn(mpn), source))
        self.con.commit()

    def confirm_param(self, mpn: str, param: str, source: str, who: str, value: Optional[float] = None) -> None:
        if value is not None:
            self.con.execute("UPDATE param_values SET value=? WHERE mpn_norm=? AND param=? AND source=?",
                             (value, normalize_mpn(mpn), param, source))
        self.con.execute("UPDATE param_values SET confirmed=1, confirmed_by=?, confirmed_at=? WHERE mpn_norm=? AND param=? AND source=?",
                         (who, now(), normalize_mpn(mpn), param, source))
        self.con.commit()

    def confirm_all_parsed(self, mpn: str, who: str) -> int:
        cur = self.con.execute("UPDATE param_values SET confirmed=1, confirmed_by=?, confirmed_at=? WHERE mpn_norm=? AND source='parsed_datasheet' AND confirmed=0",
                               (who, now(), normalize_mpn(mpn)))
        self.con.commit()
        return cur.rowcount

    def unconfirmed_parsed(self) -> List[dict]:
        return [dict(r) for r in self.con.execute(
            "SELECT p.mpn, v.* FROM param_values v JOIN parts p USING(mpn_norm) WHERE v.source='parsed_datasheet' AND v.confirmed=0 ORDER BY p.mpn, v.param")]

    # ---- datasheet cache ----
    def record_pdf(self, mpn: str, path: str, pdf_hash: str, mtime: float, size: int, status: str, note: str = "") -> None:
        n = self.upsert_part(mpn)
        self.con.execute("UPDATE parts SET pdf_path=?, pdf_hash=?, pdf_mtime=?, pdf_size=?, parsed_date=?, parse_status=?, parse_note=? WHERE mpn_norm=?",
                         (path, pdf_hash, mtime, size, now(), status, note, n))
        self.con.commit()

    # ---- seed + CSV ----
    def ensure_seed(self) -> int:
        r = self.con.execute("SELECT value FROM meta WHERE key='seed_loaded'").fetchone()
        if r:
            return 0
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "seed_parts.csv")
        n = 0
        if os.path.exists(p):
            n = self.import_params_csv(p, default_source="seed_generic")
        self.con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('seed_loaded',?)", (now(),))
        self.con.commit()
        return n

    def import_params_csv(self, path: str, default_source: str = "manual_entry") -> int:
        """CSV columns: mpn,manufacturer,category,description,param,value,unit,source,note  (long format, one param per row)."""
        n = 0
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
                if not r.get("mpn") or not r.get("param"):
                    continue
                try:
                    val = float(r["value"]) if r.get("value") else None
                except ValueError:
                    continue
                self.upsert_part(r["mpn"], r.get("manufacturer", ""), r.get("category", ""), r.get("description", ""))
                src = r.get("source") or default_source
                self.set_param(r["mpn"], r["param"], val, src if src in ("manual_entry", "parsed_datasheet", "seed_generic") else default_source,
                               unit=r.get("unit", ""), note=r.get("note", ""), confirmed=True if src != "parsed_datasheet" else False)
                n += 1
        return n

    def export_params_csv(self, path: str) -> int:
        rows = self.con.execute("SELECT p.mpn,p.manufacturer,p.category,p.description,v.param,v.value,v.unit,v.source,v.confirmed,v.confirmed_by,v.note "
                                "FROM param_values v JOIN parts p USING(mpn_norm) ORDER BY p.mpn,v.param").fetchall()
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["mpn", "manufacturer", "category", "description", "param", "value", "unit", "source", "confirmed", "confirmed_by", "note"])
            for r in rows:
                w.writerow(list(r))
        return len(rows)
