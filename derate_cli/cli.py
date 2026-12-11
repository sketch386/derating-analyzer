"""Headless pipeline: parse -> rails -> tracer -> derating / FMEA / EEE -> CSV, HTML and PDF. Fallback if the GUI fails."""
from __future__ import annotations
import argparse, json, os, sys
from fluxderate import __version__
from fluxderate.analysis import Analysis
from fluxderate.engine.standards import StandardSet, list_standards
from fluxderate.project import Project
from fluxderate.rails.railmap import RailMap
from fluxderate.reporting import reports as R
from fluxderate.reporting.pdfexport import html_to_pdf
from fluxderate.settings import load_settings


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m derate_cli", description="Derating + FMEA + EEE parts analysis (local/offline). Writes CSV/HTML/PDF reports.")
    ap.add_argument("--project", help="project.derate.json (all other flags override what is stored in it for this run)")
    ap.add_argument("--netlist"); ap.add_argument("--bom"); ap.add_argument("--rails", help="rail definition file (.yaml/.yml or .csv)")
    ap.add_argument("--pin-names", help="optional RefDes,Pin,PinName CSV for netlists that carry no pin names")
    ap.add_argument("--out", default="derate_out", help="output folder (default derate_out)")
    ap.add_argument("--standard", help="standard id: " + ", ".join(s["id"] for s in list_standards()))
    ap.add_argument("--class", dest="cls", help="class/level id (e.g. level1)")
    ap.add_argument("--ambient", type=float, help="ambient temperature, deg C")
    ap.add_argument("--datasheet-root"); ap.add_argument("--apl", help="APL/AVL/FFF CSV/xlsx file or folder"); ap.add_argument("--db", help="parts DB sqlite file")
    ap.add_argument("--settings", help="settings.json to use instead of ~/.fluxderate/settings.json")
    ap.add_argument("--profile", help="EEE requirement profile id (class1_flight, class2_flight, class3, commercial)")
    ap.add_argument("--accept-inferred", action="store_true", help="accept ALL tracer-proposed rail voltages (recorded in the report header; review them!)")
    ap.add_argument("--no-pdf", action="store_true"); ap.add_argument("--save-project", help="write the resulting project file here")
    ap.add_argument("--version", action="version", version=__version__)
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    proj = Project.load(a.project) if a.project else Project()
    f = proj.files
    for k in ("netlist", "bom", "rails"):
        v = getattr(a, k)
        if v:
            f[k] = os.path.abspath(v)
    if a.pin_names:
        f["pin_names"] = os.path.abspath(a.pin_names)
    if f.get("rails") and os.path.isfile(f["rails"]) and not proj.data["rails"]:
        proj.set_rail_map(RailMap.load(f["rails"]))
    if a.ambient is not None:
        proj.data["ambient_c"] = a.ambient
    if a.profile:
        proj.data["eee"]["profile"] = a.profile
    settings = load_settings(a.settings or "")
    for k, v in (("datasheet_root", a.datasheet_root), ("apl_path", a.apl), ("parts_db_path", a.db)):
        if v:
            settings[k] = os.path.abspath(v)
    if not (f.get("netlist") or f.get("bom")):
        print("Nothing to do: give --project, or --netlist and/or --bom", file=sys.stderr)
        return 2
    an = Analysis(proj, settings, accept_inferred=a.accept_inferred)
    if a.standard:
        an.set_standard(a.standard, a.cls or "")
    elif a.cls:
        std = StandardSet.load((proj.data.get("standard") or {}).get("id", "eee-inst-002"), a.cls, (proj.data.get("standard") or {}).get("overrides"))
        proj.data["standard"] = std.to_project_block()
    an.run()
    os.makedirs(a.out, exist_ok=True)
    out = lambda n: os.path.join(a.out, n)
    written = []
    if an.netlist is not None:
        written += [R.derate_csv(an, out("derating_results.csv")), R.write(out("derating_report.html"), R.derate_html(an)),
                    R.unmapped_csv(an, out("unmapped_nets.csv")), R.coverage_csv(an, out("datasheet_coverage.csv")),
                    R.coverage_csv(an, out("datasheets_missing.csv"), missing_only=True)]
        rows = an.form.to_rows()
        import csv
        with open(out("inputs_form.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Category", "Target", "Parts", "Field", "Label", "Unit", "Value", "Status", "Required", "Reason", "Datasheet"])
            for r in rows:
                w.writerow([r[k] for k in ("category", "target", "parts", "field", "label", "unit", "value", "status", "required", "reason", "datasheet")])
        written.append(out("inputs_form.csv"))
        if an.fmea:
            written += [R.fmea_csv(an, an.fmea, out("fmea.csv")), R.write(out("fmea.html"), R.fmea_html(an, an.fmea))]
    if an.eee_lines:
        written += [R.eee_csv(an, an.eee_lines, out("eee_compliance.csv")), R.write(out("eee_compliance.html"), R.eee_html(an, an.eee_lines))]
    pdf_note = ""
    if not a.no_pdf:
        for base in ("derating_report", "fmea", "eee_compliance"):
            h = out(base + ".html")
            if os.path.exists(h):
                try:
                    written.append(html_to_pdf(open(h, encoding="utf-8").read(), out(base + ".pdf")))
                except RuntimeError as e:
                    pdf_note = str(e); break
    if a.save_project:
        proj.data["standard"] = an.std.to_project_block()
        proj.save(a.save_project)
        written.append(a.save_project)
    summ = an.summary()
    print(json.dumps(summ, indent=1, default=str))
    if an.unmapped:
        print("UNMAPPED nets (not checked): " + ", ".join(u.net for u in an.unmapped))
    if an.form.blocking():
        print(f"{len(an.form.blocking())} required input(s) missing - see inputs_form.csv (status 'needed')")
    for w in an.warnings:
        print("warning:", w)
    if pdf_note:
        print("note:", pdf_note)
    print("wrote:\n  " + "\n  ".join(written))
    return 0
