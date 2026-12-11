"""Single shared MPN normalisation + matching used by datasheet lookup, the parts DB and the EEE approved-parts list.
Levels (best first): exact, normalized, token (datasheet file names only), suffix (package/ordering suffix stripped -> low confidence, needs confirmation)."""
from __future__ import annotations
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

LEVEL_CONF = {"exact": 1.0, "normalized": 0.95, "token": 0.85, "suffix": 0.6}
_ORDER = {"exact": 0, "normalized": 1, "token": 2, "suffix": 3}


def normalize_mpn(s: str) -> str:
    """Upper-case, strip dashes, spaces, underscores, dots, slashes."""
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


_ORDERING_TAILS = re.compile(r"(?:[-/#_ ,](?:TR|T|REEL|NOPB|PBF|TRPBF|ND|CT|DKR|LF|RoHS|G4|R)\b.*)$", re.I)


def strip_suffixes(mpn: str) -> List[str]:
    """Return normalised candidate base part numbers with package/ordering suffix removed (longest first, original excluded)."""
    raw = (mpn or "").strip()
    bases: List[str] = []
    first = re.split(r"[/#,\s]", raw)[0] if re.search(r"[/#,\s]", raw) else raw
    t = _ORDERING_TAILS.sub("", raw).strip() or raw
    for cand in (first, t):
        n = normalize_mpn(cand)
        if n and n != normalize_mpn(raw) and n not in bases and len(n) >= 4:
            bases.append(n)
    n0 = normalize_mpn(first)
    # strip trailing letter groups (package/tape codes) after the last digit: TPS54331DR -> TPS54331
    for src in {n0, normalize_mpn(raw)}:
        m = re.match(r"^(.*\d)([A-Z]{1,5})$", src)
        if m:
            base = m.group(1)
            for cut in range(1, len(m.group(2)) + 1):
                b2 = src[: len(src) - cut]
                if re.search(r"\d$", b2) and len(b2) >= 4 and b2 not in bases and b2 != normalize_mpn(raw):
                    bases.append(b2)
    bases = sorted(set(bases), key=lambda x: -len(x))
    return bases


@dataclass
class Match:
    name: str            # the candidate name (APL MPN / file stem)
    level: str
    confidence: float
    needs_confirmation: bool
    payload: object = None
    note: str = ""


def _tokens(stem: str) -> List[str]:
    return [t for t in re.split(r"[^A-Za-z0-9]+", stem) if t]


class MatchIndex:
    """Index of candidate names -> payloads for fast MPN lookups."""

    def __init__(self, use_tokens: bool = False):
        self.use_tokens = use_tokens
        self.names: Dict[str, List[object]] = {}      # exact name -> payloads
        self.by_norm: Dict[str, List[Tuple[str, object]]] = {}
        self.by_base: Dict[str, List[Tuple[str, object]]] = {}
        self.by_token: Dict[str, List[Tuple[str, object]]] = {}

    def add(self, name: str, payload: object = None) -> None:
        self.names.setdefault(name, []).append(payload)
        n = normalize_mpn(name)
        if not n:
            return
        self.by_norm.setdefault(n, []).append((name, payload))
        for b in strip_suffixes(name):
            self.by_base.setdefault(b, []).append((name, payload))
        if self.use_tokens:
            toks = _tokens(name)
            for i in range(len(toks)):
                for j in range(i + 1, min(len(toks), i + 4) + 1):
                    w = normalize_mpn("".join(toks[i:j]))
                    if len(w) >= 3 and w != n:
                        self.by_token.setdefault(w, []).append((name, payload))

    def lookup(self, mpn: str) -> List[Match]:
        q = (mpn or "").strip()
        if not q:
            return []
        out: Dict[Tuple[str, int], Match] = {}
        nq = normalize_mpn(q)

        def put(name, payload, level, note=""):
            k = (name, id(payload))
            m = Match(name, level, LEVEL_CONF[level], level == "suffix", payload, note)
            if k not in out or _ORDER[level] < _ORDER[out[k].level]:
                out[k] = m
        for p in self.names.get(q, []):
            put(q, p, "exact")
        for name, p in self.by_norm.get(nq, []):
            put(name, p, "exact" if name == q else "normalized")
        if self.use_tokens:
            for name, p in self.by_token.get(nq, []):
                put(name, p, "token", "MPN appears as a token in the file name")
        for name, p in self.by_base.get(nq, []):
            put(name, p, "suffix", "candidate has a package/ordering suffix the query lacks")
        for b in strip_suffixes(q):
            for name, p in self.by_norm.get(b, []):
                put(name, p, "suffix", "query suffix stripped to '%s'" % b)
            if self.use_tokens:
                for name, p in self.by_token.get(b, []):
                    put(name, p, "suffix", "query suffix stripped to '%s' (file-name token)" % b)
        res = sorted(out.values(), key=lambda m: (_ORDER[m.level], m.name))
        return res

    def best(self, mpn: str) -> Optional[Match]:
        r = self.lookup(mpn)
        return r[0] if r else None


def quick_match(query: str, candidate: str, use_tokens: bool = True) -> Optional[Match]:
    ix = MatchIndex(use_tokens=use_tokens)
    ix.add(candidate)
    return ix.best(query)
