"""Local datasheet folder index + parse cache. No network access anywhere."""
from __future__ import annotations
import hashlib, os
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional
from .db import PartsDB
from .mpn_match import MatchIndex, Match, normalize_mpn
from .pdf_extract import NoPdfBackend, extract_from_pdf


def file_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class DatasheetIndex:
    def __init__(self, root: str = ""):
        self.root = root
        self.index = MatchIndex(use_tokens=True)
        self.files: List[str] = []
        self.rescan()

    def rescan(self) -> int:
        self.index = MatchIndex(use_tokens=True)
        self.files = []
        if self.root and os.path.isdir(self.root):
            for dp, dn, fn in os.walk(self.root):
                for f in fn:
                    if f.lower().endswith(".pdf"):
                        p = os.path.join(dp, f)
                        self.files.append(p)
                        self.index.add(os.path.splitext(f)[0], p)
        return len(self.files)

    def find(self, mpn: str) -> List[Match]:
        return self.index.lookup(mpn)


@dataclass
class CoverageRow:
    mpn: str
    refdes: List[str]
    status: str                    # found | needs_confirmation | missing | no_mpn
    path: str = ""
    level: str = ""
    confidence: float = 0.0
    alternatives: List[str] = field(default_factory=list)
    parse_status: str = ""
    unconfirmed_values: int = 0


def coverage(index: DatasheetIndex, mpn_refs: Dict[str, List[str]], confirmed: Optional[Dict[str, str]] = None,
             db: Optional[PartsDB] = None) -> List[CoverageRow]:
    """mpn_refs: MPN -> refdes list. confirmed: MPN -> pdf path the user accepted for a low-confidence match."""
    confirmed = confirmed or {}
    rows = []
    for mpn, refs in sorted(mpn_refs.items()):
        if not mpn:
            rows.append(CoverageRow("", refs, "no_mpn"))
            continue
        ms = index.find(mpn)
        if not ms:
            rows.append(CoverageRow(mpn, refs, "missing"))
            continue
        best = ms[0]
        r = CoverageRow(mpn, refs, "found", path=best.payload, level=best.level, confidence=best.confidence,
                        alternatives=[m.payload for m in ms[1:6]])
        if best.needs_confirmation:
            if confirmed.get(mpn) in [m.payload for m in ms]:
                r.path = confirmed[mpn]
            else:
                r.status = "needs_confirmation"
        if db is not None:
            p = db.get_part(mpn)
            if p:
                r.parse_status = p.get("parse_status", "")
            r.unconfirmed_values = len([v for v in db.get_params(mpn) if v["source"] == "parsed_datasheet" and not v["confirmed"]])
        rows.append(r)
    return rows


def ensure_parsed(db: PartsDB, mpn: str, pdf_path: str, force: bool = False) -> dict:
    """Parse the PDF unless the cached record (path+mtime+size, or hash) says it is unchanged."""
    st = os.stat(pdf_path)
    part = db.get_part(mpn)
    if part and not force and part["pdf_path"] == pdf_path and part["pdf_mtime"] == st.st_mtime and part["pdf_size"] == st.st_size \
            and part["parse_status"] in ("parsed", "no_values"):
        return {"status": part["parse_status"], "cached": True, "n": len(db.get_params(mpn))}
    h = file_hash(pdf_path)
    if part and not force and part["pdf_path"] == pdf_path and part["pdf_hash"] == h and part["parse_status"] in ("parsed", "no_values"):
        db.record_pdf(mpn, pdf_path, h, st.st_mtime, st.st_size, part["parse_status"], part["parse_note"])
        return {"status": part["parse_status"], "cached": True, "n": len(db.get_params(mpn))}
    try:
        vals, backend = extract_from_pdf(pdf_path)
    except NoPdfBackend as e:
        db.record_pdf(mpn, pdf_path, h, st.st_mtime, st.st_size, "no_backend", str(e))
        return {"status": "no_backend", "cached": False, "n": 0, "message": str(e)}
    except Exception as e:                                     # corrupt PDF etc: manual entry
        db.record_pdf(mpn, pdf_path, h, st.st_mtime, st.st_size, "error", str(e))
        return {"status": "error", "cached": False, "n": 0, "message": str(e)}
    db.delete_params(mpn, "parsed_datasheet")                  # changed file -> old parsed values and confirmations are void
    for v in vals:
        db.set_param(mpn, v.param, v.value, "parsed_datasheet", unit=v.unit if v.unit != "C" else "C", confidence=v.confidence,
                     page=v.page, snippet=v.snippet, note=v.note, confirmed=False)
    status = "parsed" if vals else "no_values"
    db.record_pdf(mpn, pdf_path, h, st.st_mtime, st.st_size, status, "backend=" + backend)
    return {"status": status, "cached": False, "n": len(vals), "backend": backend}
