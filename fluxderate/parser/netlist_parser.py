"""Netlist importers: Altium/Protel .NET text, Telesis, and simple CSV 'Net,RefDes,Pin,PinName'.
Format is auto-detected from the content; nothing here depends on the GUI."""
from __future__ import annotations
import csv, io, re
from typing import Dict, Tuple
from ..model import Netlist


def read_text(path: str) -> str:
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("latin-1", "replace")


def detect_format(text: str) -> str:
    t = text.lstrip()
    if "$NETS" in text.upper() and "$PACKAGES" in text.upper():
        return "telesis"
    first = t.splitlines()[0].strip().lower() if t else ""
    if first.startswith("[") or ("\n[\n" in text and "\n(\n" in text) or re.search(r"^\[\s*$", text, re.M):
        return "protel"
    if "," in first and ("net" in first and ("ref" in first or "designator" in first)):
        return "csv"
    if "," in first or "\t" in first:
        return "csv"
    return "unknown"


def parse_protel(text: str) -> Netlist:
    """Protel 2 / Altium '.NET':
        [            (component block)        (            (net block)
        C1                                    VCC
        CAP0603                               U1-8
        100nF                                 C1-1
        ]                                     )
    Pin designators are 'REFDES-PIN'. Optional 4th line inside net entries may carry the pin name 'U1-8 VCC'."""
    nl = Netlist(format="protel")
    lines = [l.rstrip() for l in text.splitlines()]
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if ln == "[":
            blk = []
            i += 1
            while i < len(lines) and lines[i].strip() != "]":
                if lines[i].strip():
                    blk.append(lines[i].strip())
                i += 1
            if blk:
                rd = blk[0]
                c = nl.components.setdefault(rd, {"footprint": "", "comment": "", "pins": {}})
                if len(blk) > 1: c["footprint"] = blk[1]
                if len(blk) > 2: c["comment"] = blk[2]
        elif ln == "(":
            blk = []
            i += 1
            while i < len(lines) and lines[i].strip() != ")":
                if lines[i].strip():
                    blk.append(lines[i].strip())
                i += 1
            if blk:
                net = blk[0]
                nl.nets.setdefault(net, [])
                for ent in blk[1:]:
                    parts = ent.split()
                    tok = parts[0]
                    name = parts[1] if len(parts) > 1 else ""
                    m = re.match(r"^(.+)-([^-]+)$", tok)
                    if not m:
                        continue
                    nl.add_pin(net, m.group(1), m.group(2), name)
        i += 1
    return nl


def parse_telesis(text: str) -> Netlist:
    """Telesis: $PACKAGES section "'FOOTPRINT' ! 'VALUE' ; U1 U2" and $NETS "NET ; U1.1 C1.2"."""
    nl = Netlist(format="telesis")
    sect = ""
    buf = ""
    entries = []
    for raw in text.splitlines():
        ln = raw.strip()
        if ln.startswith("$"):
            if buf:
                entries.append((sect, buf)); buf = ""
            sect = ln.upper()
            continue
        if not ln or ln.startswith("%") or ln.startswith("#"):
            continue
        buf += " " + ln
        if not ln.endswith(","):
            entries.append((sect, buf)); buf = ""
    if buf:
        entries.append((sect, buf))
    for sect, e in entries:
        e = e.strip()
        if ";" not in e:
            continue
        head, tail = e.split(";", 1)
        if sect.startswith("$PACKAGES"):
            segs = [s.strip().strip("'\"") for s in head.split("!")]
            fp = segs[0]
            comment = segs[1] if len(segs) > 1 else ""
            for rd in tail.replace(",", " ").split():
                c = nl.components.setdefault(rd, {"footprint": "", "comment": "", "pins": {}})
                c["footprint"], c["comment"] = fp, comment
        elif sect.startswith("$NETS"):
            net = head.strip().strip("'\"")
            nl.nets.setdefault(net, [])
            for tok in tail.replace(",", " ").split():
                m = re.match(r"^(.+)\.([^.]+)$", tok)
                if m:
                    nl.add_pin(net, m.group(1), m.group(2))
    return nl


_CSV_ALIASES = {
    "net": ["net", "netname", "net name"],
    "refdes": ["refdes", "ref", "reference", "designator", "component", "ref des", "reference designator"],
    "pin": ["pin", "pin number", "pinnumber", "pin no", "pin designator", "pin#"],
    "pinname": ["pinname", "pin name", "name", "function", "pin function"],
}


def parse_csv(text: str) -> Netlist:
    nl = Netlist(format="csv")
    sample = text[:2000]
    delim = "\t" if sample.count("\t") > sample.count(",") else (";" if sample.count(";") > sample.count(",") else ",")
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    if not rows:
        return nl
    hdr = [h.strip().lower() for h in rows[0]]
    idx = {}
    for key, al in _CSV_ALIASES.items():
        for a in al:
            if a in hdr:
                idx[key] = hdr.index(a); break
    if not all(k in idx for k in ("net", "refdes", "pin")):
        raise ValueError("CSV netlist needs columns Net, RefDes, Pin (and optionally PinName); found: " + ", ".join(rows[0]))
    for r in rows[1:]:
        if not r or not any(c.strip() for c in r):
            continue
        g = lambda k: r[idx[k]].strip() if k in idx and idx[k] < len(r) else ""
        if g("net") and g("refdes"):
            nl.add_pin(g("net"), g("refdes"), g("pin"), g("pinname"))
    return nl


def parse_netlist_text(text: str, fmt: str = "") -> Netlist:
    fmt = fmt or detect_format(text)
    if fmt == "protel": return parse_protel(text)
    if fmt == "telesis": return parse_telesis(text)
    if fmt == "csv": return parse_csv(text)
    raise ValueError("Unrecognised netlist format (expected Protel/Altium .NET, Telesis, or CSV Net,RefDes,Pin,PinName)")


def parse_netlist(path: str) -> Netlist:
    nl = parse_netlist_text(read_text(path))
    nl.source = path
    return nl


def parse_pin_names_csv(text: str) -> Dict[Tuple[str, str], str]:
    """Optional sidecar 'RefDes,Pin,PinName' for netlist formats that carry no pin names (Protel)."""
    out = {}
    rows = list(csv.reader(io.StringIO(text)))
    if not rows: return out
    hdr = [h.strip().lower() for h in rows[0]]
    try:
        ir, ip = hdr.index("refdes"), hdr.index("pin")
        inm = hdr.index("pinname")
    except ValueError:
        raise ValueError("pin-name CSV needs columns RefDes, Pin, PinName")
    for r in rows[1:]:
        if len(r) > max(ir, ip, inm):
            out[(r[ir].strip(), r[ip].strip())] = r[inm].strip()
    return out
