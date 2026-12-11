"""CSV / HTML (and PDF via reporting.pdfexport) outputs for derating, FMEA and EEE compliance, all with the same audit header."""
from __future__ import annotations
import csv, datetime as _dt, html, io, os
from typing import Dict, List, Optional, Sequence, Tuple
from .. import __version__
from ..engine.derating_engine import DerateRow, summarize as derate_summary, failure_table
from ..engine.fmea_engine import DISCLAIMER as FMEA_DISCLAIMER, FmeaResult, color_of
from ..engine.triple_e_engine import EeeLine, group_by_failure, summarize as eee_summary, REASON_TEXT
from ..project import sha256_file

EEE_DISCLAIMER = ("The approved-parts database is user-curated: this result is a lookup against YOUR locally imported APL/AVL and depends on its "
                  "completeness and correctness. A waived line is NOT a compliant line. This tool does not select parts.")
DERATE_DISCLAIMER = ("Derating results depend on the rail voltages the engineer defined/confirmed and on the ratings entered. Netlist names carry no electrical meaning. "
                     "Items tagged [VERIFY] are not verified against the controlling document. NOT-CHECKED means no conclusion - never a pass.")

esc = html.escape


def _fmt(v, d=4):
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.{d}g}"
    return str(v)


def audit_header(a, section: str) -> List[Tuple[str, str]]:
    p = a.p
    f = p.files
    h: List[Tuple[str, str]] = [("Report", section), ("Project", p.data.get("name", "")), ("Project file", p.path or "(unsaved)"),
                                ("Tool", f"Flux derating analyzer v{__version__} (local, offline)"),
                                ("Generated", _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")), ("Reviewer", p.data.get("reviewer") or a.settings.get("reviewer_name", ""))]
    for key, label in (("netlist", "Netlist"), ("bom", "BOM"), ("rails", "Rail map file")):
        if f.get(key):
            hh = sha256_file(f[key])
            h.append((label, f"{f[key]}  sha256={hh[:16] + '…' if hh else 'file not found'}"))
    std = a.std
    if std:
        h.append(("Derating standard", f"{std.name} - class/level: {std.class_name()}"))
        h.append(("Factor file", f"{std.id} v{std.version}  sha256={std.file_hash[:16]}…"))
        h.append(("Standard note", std.status_note))
        h.append(("Factor overrides", "; ".join(std.override_summary()) or "none (all factors are standard defaults)"))
    h.append(("Ambient / thresholds", f"Ta={p.data['ambient_c']:g} C; WARN when applied > {p.data['warn_fraction']:g} x allowable"))
    src: Dict[str, int] = {}
    for r in a.derate_rows:
        if r.data_source:
            src[r.data_source] = src.get(r.data_source, 0) + 1
    h.append(("Parts DB", f"{a.settings.get('parts_db_path')}; rating sources used: " + (", ".join(f"{k} x{v}" for k, v in sorted(src.items())) or "none")))
    if a.inferred_accepted:
        h.append(("Inferred rails auto-accepted", ", ".join(a.inferred_accepted) + "  (accepted by --accept-inferred, NOT individually confirmed)"))
    return h


def eee_header(a) -> List[Tuple[str, str]]:
    h = audit_header(a, "EEE parts compliance (triple-E)")
    e = a.p.data["eee"]
    req = a.requirements
    prof = req.profiles()[e.get("profile", "class1_flight")]["name"] if req else e.get("profile")
    h += [("EEE profile", prof), ("Requirements file", f"v{req.version()} sha256={req.file_hash[:16]}…" + (" + project override" if e.get("requirements_override") else "")),
          ("Waivers", f"{sum(1 for L in a.eee_lines if L.status == 'WAIVED')} line(s) waived (waived is NOT compliant); {len(e.get('waivers') or {})} waiver record(s) in the project"),
          ("Mission radiation profile", ", ".join(f"{k}={v}" for k, v in (e.get("rad_profile") or {}).items()) or "not entered")]
    from ..partsdb.apl import apl_sources
    for s in apl_sources(a.db):
        h.append(("APL/AVL source", f"{s['file']} [{s['kind']}{'/' + s['report'] if s['report'] else ''}] sha256={str(s['file_hash'])[:16]}… imported {s['imported_at']} "
                                    f"loaded={s['rows_loaded']} rejected={s['rows_rejected']}" + ("  *** EXAMPLE DATA - NOT REAL APPROVALS ***" if s["is_example"] else "")))
    return h


# ------------------------------------------------------------------ html helpers
CSS = ("body{font-family:Segoe UI,Arial,sans-serif;font-size:10pt;color:#111} h1{font-size:16pt} h2{font-size:12pt;margin-top:14px} "
       "table{border-collapse:collapse;width:100%} th,td{border:1px solid #999;padding:2px 4px;font-size:8.5pt;vertical-align:top} "
       "th{background:#ddd} .hdr td{font-size:9pt;border:1px solid #bbb} .warn{background:#fff3cd;border:1px solid #c90;padding:4px}")
ROWCOL = {"FAIL": "#ffc9c9", "WARN": "#fff3b0", "PASS": "#d4f0d4", "NOT-CHECKED": "#e3e3e3", "red": "#ffc9c9", "yellow": "#fff3b0", "green": "#d4f0d4",
          "NON-COMPLIANT": "#ffc9c9", "COMPLIANT": "#d4f0d4", "WAIVED": "#cfe3ff"}


def html_table(headers: Sequence[str], rows: Sequence[Sequence], colors: Optional[Sequence[str]] = None) -> str:
    out = ["<table><tr>" + "".join(f"<th>{esc(h)}</th>" for h in headers) + "</tr>"]
    for i, r in enumerate(rows):
        bg = f' bgcolor="{colors[i]}"' if colors and colors[i] else ""
        out.append(f"<tr{bg}>" + "".join(f"<td>{esc(_fmt(c))}</td>" for c in r) + "</tr>")
    out.append("</table>")
    return "".join(out)


def header_html(hdr: List[Tuple[str, str]], disclaimer: str = "") -> str:
    s = "<table class='hdr'>" + "".join(f"<tr><td><b>{esc(k)}</b></td><td>{esc(v)}</td></tr>" for k, v in hdr) + "</table>"
    if disclaimer:
        s += f"<p class='warn'><b>{esc(disclaimer)}</b></p>"
    return s


def page(title: str, body: str) -> str:
    return f"<html><head><meta charset='utf-8'><title>{esc(title)}</title><style>{CSS}</style></head><body><h1>{esc(title)}</h1>{body}</body></html>"


def _hdr_lines(f, hdr, disclaimer: str = "") -> None:
    """Audit header as '# key: value' comment lines at the top of a CSV (readers can skip lines starting with '#')."""
    for k, v in hdr:
        f.write("# %s: %s\n" % (k, str(v).replace("\r", " ").replace("\n", " ")))
    if disclaimer:
        f.write("# %s\n" % disclaimer.replace("\n", " "))


def write(path: str, text: str) -> str:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


# ------------------------------------------------------------------ derating
DERATE_COLS = [("refdes", "Part"), ("mpn", "MPN"), ("part_type", "Type"), ("check", "Check"), ("net", "Net / rail"), ("pins", "Pins"),
               ("applied", "Applied stress"), ("rated", "Rated"), ("unit", "Unit"), ("ratio", "Ratio (applied/rated)"), ("limit", "Limit (derating factor)"),
               ("allowable", "Allowable"), ("margin_pct", "Margin %"), ("status", "Status"), ("reason", "Basis / reason"), ("standard", "Standard"),
               ("class_id", "Class/level"), ("factor_key", "Factor set"), ("factor_detail", "Factor: default or overridden"), ("source_doc", "Factor source"),
               ("data_source", "Rating source"), ("basis", "Voltage basis"), ("verify", "VERIFY tag"), ("partial", "Partially checked"), ("eee_badge", "EEE badge"), ("notes", "Notes")]


def derate_dicts(rows: List[DerateRow]) -> List[dict]:
    out = []
    for r in rows:
        d = r.to_dict()
        d["margin_pct"] = None if r.margin is None else round(r.margin * 100, 1)
        out.append(d)
    return out


def derate_csv(a, path: str, sort: str = "status") -> str:
    ds = derate_dicts(sorted_rows(a.derate_rows, sort))
    with open(path, "w", newline="", encoding="utf-8") as f:
        _hdr_lines(f, audit_header(a, "Derating analysis"), DERATE_DISCLAIMER)
        w = csv.writer(f)
        w.writerow([h for _k, h in DERATE_COLS])
        for d in ds:
            w.writerow([("; ".join(d[k]) if isinstance(d[k], list) else d[k]) if k in ("notes", "reason") else _fmt(d[k]) for k, _h in DERATE_COLS])
    return path


def sorted_rows(rows: List[DerateRow], sort: str = "status") -> List[DerateRow]:
    order = {"FAIL": 0, "WARN": 1, "NOT-CHECKED": 2, "PASS": 3}
    if sort == "status":
        return sorted(rows, key=lambda r: (order.get(r.status, 9), r.margin if r.margin is not None else 9, r.refdes))
    return list(rows)


def unmapped_rows(a) -> List[List]:
    out = []
    for u in a.unmapped:
        pins = "; ".join(f"{rd}.{pin}{'(' + nm + ')' if nm else ''}" for rd, pin, nm, _r in u.pins)
        out.append([u.net, pins, u.reason, "" if u.inferred_voltage is None else f"{u.inferred_voltage:g} V ({u.inferred_source})", u.suggestion])
    return out


def unmapped_csv(a, path: str) -> str:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Net", "Components / pins", "Reason", "Tracer proposal (needs confirmation)", "Name-pattern suggestion"])
        w.writerows(unmapped_rows(a))
    return path


def coverage_rows(a) -> List[List]:
    out = []
    for c in a.coverage:
        out.append([c.mpn or "(no MPN)", ",".join(c.refdes), {"found": "found", "missing": "DATASHEET MISSING", "needs_confirmation": "match needs confirmation", "no_mpn": "no MPN"}[c.status],
                    c.path, c.level, c.parse_status, c.unconfirmed_values])
    return out


def coverage_summary(a) -> str:
    found = sum(1 for c in a.coverage if c.status == "found")
    tot = sum(1 for c in a.coverage if c.mpn)
    return f"{found} of {tot} parts have local datasheets"


def coverage_csv(a, path: str, missing_only: bool = False) -> str:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["MPN", "RefDes", "Status", "File", "Match level", "Parse status", "Unconfirmed parsed values"])
        for r in coverage_rows(a):
            if not missing_only or r[2] != "found":
                w.writerow(r)
    return path


def derate_html(a) -> str:
    rows = a.derate_rows
    summ = derate_summary(rows)
    hdr = audit_header(a, "Derating analysis report")
    body = header_html(hdr, DERATE_DISCLAIMER)
    body += (f"<h2>Summary</h2><p><b>PASS {summ['PASS']} &nbsp; WARN {summ['WARN']} &nbsp; FAIL {summ['FAIL']} &nbsp; NOT-CHECKED {summ['NOT-CHECKED']}</b> &nbsp; | &nbsp; "
             f"unmapped nets: {len(a.unmapped)} &nbsp; | &nbsp; {esc(coverage_summary(a))}</p>")
    fails = failure_table(rows)
    body += "<h2>FAILURE table (worst margin first)</h2>"
    if fails:
        body += html_table(["Part", "Check", "Net / rail", "Applied", "Rated", "Allowable", "Margin %", "Limit", "Standard / class", "Factor", "Notes"],
                           [[r.refdes, r.check, r.net, r.applied, r.rated, r.allowable, None if r.margin is None else round(r.margin * 100, 1), r.limit,
                             f"{r.standard} / {r.class_id}", r.factor_detail, "; ".join(r.notes)] for r in fails], ["#ffc9c9"] * len(fails))
    else:
        body += "<p>No failures.</p>"
    body += "<h2>Unmapped nets (power pins without a rail mapping - not checked)</h2>"
    body += html_table(["Net", "Components / pins", "Reason", "Tracer proposal", "Suggestion"], unmapped_rows(a)) if a.unmapped else "<p>None.</p>"
    body += "<h2>All results</h2>"
    heads = ["Part", "MPN", "Check", "Net / rail", "Applied", "Rated", "Ratio", "Limit", "Status", "Std / class", "Factor", "Rating source", "Voltage basis", "EEE", "Basis / notes"]
    rr = sorted_rows(rows)
    body += html_table(heads, [[r.refdes, r.mpn, r.check, r.net, r.applied, r.rated, r.ratio, r.limit, r.status, f"{r.standard}/{r.class_id}", f"{r.factor_key} {r.factor_detail}",
                                r.data_source, r.basis, r.eee_badge, (r.reason + ("; " if r.notes else "") + "; ".join(r.notes) + (" " + r.verify if r.verify else ""))] for r in rr],
                       [ROWCOL.get(r.status) for r in rr])
    partial = [r for r in rows if r.partial]
    if partial:
        body += "<h2>Partially checked components</h2><p>" + esc(", ".join(sorted({r.refdes for r in partial}))) + " - connected to unmapped nets; only mapped rails were evaluated.</p>"
    body += "<h2>Datasheet coverage</h2><p><b>" + esc(coverage_summary(a)) + "</b></p>" + html_table(["MPN", "RefDes", "Status", "File", "Match", "Parse", "Unconfirmed values"], coverage_rows(a))
    return page("Derating analysis report", body)


# ------------------------------------------------------------------ FMEA
FMEA_COLS = [("item", "Item/Component"), ("function", "Function"), ("failure_mode", "Failure Mode"), ("cause", "Failure Cause"), ("local_effect", "Local Effect"),
             ("downstream_effect", "Downstream/System Effect"), ("S", "Severity"), ("O", "Occurrence"), ("D", "Detection"), ("rpn", "RPN"), ("action", "Recommended Action"),
             ("reviewed", "Reviewed"), ("notes", "Reviewer notes"), ("rationale", "S/O/D default rationale"), ("edited_fields", "Edited fields"), ("flag", "New?"), ("source", "Source")]


def fmea_header(a, res: FmeaResult) -> List[Tuple[str, str]]:
    from ..engine.fmea_engine import FmeaDefaults
    d = FmeaDefaults()
    c = res.counts()
    t = res.thresholds
    h = audit_header(a, "FMEA (draft)")
    h += [("Scoring scale", "Severity/Occurrence/Detection 1-10, RPN=SxOxD; defaults from fmea_defaults.json v%s sha256=%s… (suggestions with rationale)" % (d.data["version"], d.file_hash[:16])),
          ("Thresholds", f"RED if RPN >= {t.get('red')} or Severity >= {t.get('sev_flag')}; YELLOW if RPN >= {t.get('yellow')}; else GREEN"),
          ("Rows", f"{c['rows']} total; reviewed {c['reviewed']}; UNREVIEWED {c['unreviewed']}; red {c['red']}, yellow {c['yellow']}, green {c['green']}; new {c['new']}, removed {c['removed']}")]
    sc = a.p.data["fmea"].get("safety_critical", {})
    if sc.get("nets") or sc.get("parts"):
        h.append(("Safety-critical tags", f"nets: {', '.join(sc.get('nets', [])) or '-'}; parts: {', '.join(sc.get('parts', [])) or '-'}"))
    return h


def fmea_csv(a, res: FmeaResult, path: str) -> str:
    with open(path, "w", newline="", encoding="utf-8") as f:
        _hdr_lines(f, fmea_header(a, res), FMEA_DISCLAIMER)
        w = csv.writer(f)
        w.writerow([h for _k, h in FMEA_COLS])
        for r in res.rows:
            d = r.to_dict()
            w.writerow([_fmt(d[k]) for k, _h in FMEA_COLS])
    return path


def fmea_html(a, res: FmeaResult) -> str:
    body = header_html(fmea_header(a, res), FMEA_DISCLAIMER)
    cols = [(k, h) for k, h in FMEA_COLS if k not in ("edited_fields", "source")]
    rows = [[r.to_dict()[k] if k != "reviewed" else ("yes" if r.reviewed else "NO - unreviewed") for k, _h in cols] for r in res.rows]
    body += "<h2>FMEA table (RPN descending)</h2>" + html_table([h for _k, h in cols], rows, [ROWCOL[color_of(r, res.thresholds)] for r in res.rows])
    if res.new_keys:
        body += "<h2>New rows since last generation</h2><p>" + esc(", ".join(res.new_keys)) + "</p>"
    if res.removed_keys:
        body += "<h2>Rows no longer generated (netlist changed)</h2><p>" + esc(", ".join(res.removed_keys)) + "</p>"
    return page("FMEA (DRAFT)", body)


# ------------------------------------------------------------------ EEE
EEE_COLS = ["Line", "RefDes", "Qty", "MPN", "Manufacturer", "Category", "Result", "On APL", "Screening", "Vendor (AVL)", "Radiation", "Reasons", "Alternates (suggestions)", "Waiver"]


def eee_rows(lines: List[EeeLine]) -> List[List]:
    out = []
    for L in lines:
        ch = L.checks
        wv = ""
        if L.waiver:
            wv = f"{L.waiver.get('id', '')} | {L.waiver.get('rationale', '')} | approver {L.waiver.get('approver', '')} | {L.waiver.get('date', '')} (underlying: {L.underlying})"
        out.append([L.line_no, ",".join(L.refdes), L.quantity, L.mpn, L.manufacturer, L.category,
                    L.status, f"{ch['apl'].status} {ch['apl'].code}".strip(), f"{ch['screening'].status} {ch['screening'].code}".strip(),
                    f"{ch['avl'].status} {ch['avl'].code}".strip(), f"{ch['rad'].status} {ch['rad'].code}".strip(),
                    "; ".join(f"{c}: {t}" for c, t in (L.reasons or [(k, v.text) for k, v in ch.items() if k != 'alternates' and v.status in ('FAIL', 'NOT-CHECKED')])),
                    ", ".join(x["mpn"] for x in L.alternates), wv])
    return out


def eee_csv(a, lines: List[EeeLine], path: str) -> str:
    with open(path, "w", newline="", encoding="utf-8") as f:
        _hdr_lines(f, eee_header(a), EEE_DISCLAIMER)
        w = csv.writer(f)
        w.writerow(EEE_COLS)
        for r in sorted(eee_rows(lines), key=lambda r: ({"NON-COMPLIANT": 0, "NOT-CHECKED": 1, "WAIVED": 2, "COMPLIANT": 3}[r[6]], r[0])):
            w.writerow([_fmt(c) for c in r])
    return path


def eee_html(a, lines: List[EeeLine]) -> str:
    s = eee_summary(lines)
    body = header_html(eee_header(a), EEE_DISCLAIMER)
    body += (f"<h2>Summary</h2><p><b>{s['COMPLIANT']} of {s['lines']} BOM lines compliant</b> (non-compliant {s['NON-COMPLIANT']}, not checked {s['NOT-CHECKED']}, waived {s['WAIVED']}); "
             f"by unique MPN: {s['mpn_COMPLIANT']} of {s['unique_mpns']} compliant; {s['no_mpn_lines']} line(s) have no MPN.</p>")
    rows = eee_rows(lines)
    order = sorted(range(len(lines)), key=lambda i: ({"NON-COMPLIANT": 0, "NOT-CHECKED": 1, "WAIVED": 2, "COMPLIANT": 3}[lines[i].status], lines[i].line_no))
    body += "<h2>Lines (non-compliant first)</h2>" + html_table(EEE_COLS, [rows[i] for i in order], [ROWCOL.get(lines[i].status) for i in order])
    g = group_by_failure(lines)
    body += "<h2>Drill-down by failure type</h2>"
    for code in sorted(g):
        body += f"<h3>{esc(code)} - {esc(REASON_TEXT.get(code, ''))} ({len(g[code])})</h3><p>" + esc("; ".join(f"line {L.line_no} {L.mpn or ','.join(L.refdes)}{' [WAIVED]' if L.status == 'WAIVED' else ''}" for L in g[code])) + "</p>"
    return page("EEE parts compliance (triple-E)", body)
