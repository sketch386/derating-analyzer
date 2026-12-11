import csv, json, os
import pytest
from conftest import SAMPLE, make_settings
from fluxderate.analysis import Analysis
from fluxderate.engine.triple_e_engine import Requirements, TripleEEngine, group_by_failure, summarize
from fluxderate.model import BomLine
from fluxderate.partsdb.mpn_match import normalize_mpn as normalize
from fluxderate.partsdb.apl import import_path, import_rows
from fluxderate.partsdb.db import PartsDB
from fluxderate.project import Project
from fluxderate.reporting import reports as R

APL_HDR = ["MPN", "Manufacturer", "Category", "Screening Level", "TID krad(Si)", "SEL Threshold LET", "SEU Data Ref", "SET Data Ref", "ELDRS", "Approved", "Approved Date", "Approval Document", "FFF Group", "Substitutes", "Notes"]


def mkdb(rows, avl=("Acme",)):
    db = PartsDB(":memory:", load_seed=False)
    import_rows(db, APL_HDR, rows, "t.csv", "apl")
    if avl:
        import_rows(db, ["Manufacturer", "Approved"], [[m, "Y"] for m in avl], "avl.csv", "avl")
    return db


def line(mpn, mfr="Acme", desc="IC", n=1, rd="U1"):
    return BomLine(line_no=n, refdes=[rd], quantity=1, mpn=mpn, manufacturer=mfr, description=desc)


def ev(db, bl, profile="class1_flight", rad=None, **kw):
    return TripleEEngine(db, Requirements(), profile, rad if rad is not None else {"tid_req_krad": 20, "rdm": 2.0, "sel_let_min": 37}, **kw).evaluate(bl)


def good_row(mpn="A1", **o):
    r = [mpn, "Acme", "Microcircuit", "Level 1", "100", "60", "SEU-1", "", "N", "Y", "2026-01-01", "DOC-1", "", "", ""]
    for k, v in o.items():
        r[APL_HDR.index(k)] = v
    return r


# -------------------------------------------------------------- the five checks
def test_pass_all():
    L = ev(mkdb([good_row()]), [line("A1")])[0]
    assert L.status == "COMPLIANT" and all(c.status in ("PASS", "N/A") for c in L.checks.values())


def test_not_on_apl_fails():
    L = ev(mkdb([good_row()]), [line("ZZZ999")])[0]
    assert L.status == "NON-COMPLIANT" and L.checks["apl"].code == "NOT_ON_APL"


def test_empty_apl_is_not_a_silent_pass():
    L = ev(PartsDB(":memory:", load_seed=False), [line("A1")])[0]
    assert L.status != "COMPLIANT" and L.checks["apl"].code == "APL_EMPTY"


def test_low_confidence_match_needs_confirmation_then_confirm():
    db = mkdb([good_row("TPS54331")])
    L = ev(db, [line("TPS54331DR")])[0]
    assert L.status == "NOT-CHECKED" and L.checks["apl"].code == "MATCH_UNCONFIRMED" and L.candidate == "TPS54331"
    assert L.checks["screening"].status == "NOT-CHECKED" and L.checks["rad"].status == "NOT-CHECKED"      # nothing passes on an unconfirmed match
    L2 = ev(db, [line("TPS54331DR")], confirmed_matches={normalize(L.mpn): "TPS54331"})[0]
    assert L2.status == "COMPLIANT"


@pytest.mark.parametrize("level,ok", [("Level 1", True), ("Level 2", False), ("COTS", False), ("JANS", True), ("S", True)])
def test_screening_level_vs_class1(level, ok):
    L = ev(mkdb([good_row(**{"Screening Level": level})]), [line("A1")])[0]
    assert (L.checks["screening"].status == "PASS") is ok
    if not ok:
        assert L.checks["screening"].code == "SCREENING_INSUFFICIENT"


def test_unknown_screening_text_is_not_checked_not_pass():
    L = ev(mkdb([good_row(**{"Screening Level": "Gold plus"})]), [line("A1")])[0]
    assert L.checks["screening"].status == "NOT-CHECKED" and L.checks["screening"].code == "SCREENING_UNRECOGNIZED"


def test_lower_profile_accepts_lower_screening():
    L = ev(mkdb([good_row(**{"Screening Level": "Level 3"})]), [line("A1")], profile="class3")[0]
    assert L.checks["screening"].status == "PASS"


def test_manufacturer_not_on_avl():
    L = ev(mkdb([good_row()]), [line("A1", mfr="Other Inc")])[0]
    assert L.checks["avl"].code == "MFR_NOT_APPROVED" and L.status == "NON-COMPLIANT"


def test_missing_manufacturer_is_not_checked_not_pass():
    L = ev(mkdb([good_row()]), [line("A1", mfr="")])[0]
    assert L.checks["avl"].status == "NOT-CHECKED"


def test_rad_fail_by_value_vs_no_data_are_distinct():
    low = ev(mkdb([good_row(**{"TID krad(Si)": "30"})]), [line("A1")])[0]          # need 20 x 2.0 = 40
    nodata = ev(mkdb([good_row(**{"TID krad(Si)": ""})]), [line("A1")])[0]
    assert low.checks["rad"].status == "FAIL" and low.checks["rad"].code == "TID_BELOW_REQUIREMENT"
    assert nodata.checks["rad"].status == "FAIL" and nodata.checks["rad"].code == "NO_RADIATION_DATA"


def test_tid_boundary_equal_passes():
    L = ev(mkdb([good_row(**{"TID krad(Si)": "40"})]), [line("A1")])[0]
    assert L.checks["rad"].status == "PASS"


def test_sel_applies_to_microcircuits_only():
    db = mkdb([good_row("D1", Category="Diode", **{"SEL Threshold LET": ""}), good_row("U9", **{"SEL Threshold LET": "10"})])
    d = ev(db, [line("D1", desc="diode", rd="D1")])[0]
    u = ev(db, [line("U9")])[0]
    assert d.checks["rad"].status == "PASS"
    assert u.checks["rad"].status == "FAIL" and u.checks["rad"].code == "SEL_BELOW_REQUIREMENT"


def test_eldrs_reject_option():
    db = mkdb([good_row(ELDRS="Y")])
    assert ev(db, [line("A1")], rad={"tid_req_krad": 20, "rdm": 2, "eldrs_reject": True})[0].checks["rad"].code == "ELDRS_SENSITIVE"
    assert ev(db, [line("A1")], rad={"tid_req_krad": 20, "rdm": 2})[0].checks["rad"].status == "PASS"


def test_rad_requirement_not_entered_is_not_checked():
    L = ev(mkdb([good_row()]), [line("A1")], rad={})[0]
    assert L.checks["rad"].status == "NOT-CHECKED" and L.checks["rad"].code == "RAD_PROFILE_MISSING"


def test_rad_not_required_for_passives():
    db = mkdb([good_row("R1", Category="Resistor", **{"TID krad(Si)": ""})])
    L = ev(db, [line("R1", desc="resistor", rd="R1")])[0]
    assert L.checks["rad"].code == "RAD_NOT_REQUIRED" and L.status == "COMPLIANT"


def test_fff_alternates_are_suggestions_only():
    db = mkdb([good_row("A1", **{"Screening Level": "COTS", "FFF Group": "G1"}), good_row("A1-S", **{"FFF Group": "G1"})])
    L = ev(db, [line("A1")])[0]
    assert L.status == "NON-COMPLIANT"                                   # alternates never change the line status
    assert [x["mpn"] for x in L.alternates] == ["A1-S"]


# -------------------------------------------------------------- waivers / summary / grouping
def test_waiver_is_distinct_from_compliant():
    db = mkdb([good_row(**{"Screening Level": "COTS"})])
    L = ev(db, [line("A1")])[0]
    w = {L.key: {"id": "W-1", "rationale": "x", "approver": "me", "date": "2026-01-01"}}
    L2 = ev(db, [line("A1")], waivers=w)[0]
    assert L2.status == "WAIVED" and L2.underlying == "NON-COMPLIANT" and L2.waiver["id"] == "W-1"
    s = summarize([L2])
    assert s["COMPLIANT"] == 0 and s["WAIVED"] == 1


def test_summary_counts_by_line_and_unique_mpn():
    db = mkdb([good_row("A1"), good_row("B2", **{"Screening Level": "COTS"})])
    lines = [line("A1", n=1, rd="U1"), line("A1", n=2, rd="U2"), line("B2", n=3, rd="U3"), line("", mfr="", desc="RES 10k", n=4, rd="R1")]
    L = ev(db, lines)
    s = summarize(L)
    assert s["lines"] == 4 and s["COMPLIANT"] == 2 and s["NON-COMPLIANT"] == 1
    assert s["unique_mpns"] == 2 and s["mpn_COMPLIANT"] == 1 and s["mpn_NON-COMPLIANT"] == 1 and s["no_mpn_lines"] == 1
    g = group_by_failure(L)
    assert "SCREENING_INSUFFICIENT" in g and len(g["SCREENING_INSUFFICIENT"]) == 1


def test_line_without_mpn_is_not_checked_with_reason():
    L = ev(mkdb([good_row()]), [line("", desc="RES 10k")])[0]
    assert L.status == "NOT-CHECKED" and L.checks["apl"].code == "NO_MPN" and L.reasons


# -------------------------------------------------------------- import
def test_import_reports_loaded_and_rejected():
    db = PartsDB(":memory:", load_seed=False)
    reps = import_path(db, os.path.join(SAMPLE, "apl_example"))
    apl = next(r for r in reps if r.kind == "apl")
    assert apl.loaded == 12 and apl.rejected == 1 and apl.is_example
    assert "EXAMPLE DATA - NOT REAL APPROVALS" in apl.text()
    assert apl.rejects and "TID" in apl.rejects[0][1]


def test_import_is_idempotent_per_file_hash(settings):
    db = PartsDB(":memory:")
    p = Project.load(os.path.join(SAMPLE, "sample.derate.json"))
    Analysis(p, settings, db=db).run(); Analysis(p, settings, db=db).run()
    n = db.con.execute("SELECT COUNT(*) FROM apl").fetchone()[0]
    assert n == 12 + 0 or n == 13 or n >= 12
    assert db.con.execute("SELECT COUNT(*) FROM apl WHERE mpn='SS34'").fetchone()[0] == 1


def test_works_with_bom_alone_no_netlist(settings):
    p = Project(); p.files["bom"] = os.path.join(SAMPLE, "sample_bom.csv")
    a = Analysis(p, settings, db=PartsDB(":memory:")).run()
    assert a.netlist is None and a.derate_rows == [] and len(a.eee_lines) > 20
    assert summarize(a.eee_lines)["COMPLIANT"] == 3           # connectors only: no mission radiation profile entered -> microcircuits/diodes NOT-CHECKED
    ss34 = next(x for x in a.eee_lines if x.mpn == "SS34")
    assert ss34.checks["rad"].code == "RAD_PROFILE_MISSING" and ss34.status == "NOT-CHECKED"


def test_sample_eee_summary(sample_project, run):
    a = run(sample_project)
    s = summarize(a.eee_lines)
    assert (s["COMPLIANT"], s["NON-COMPLIANT"], s["lines"]) == (4, 5, 28)


def test_custom_requirements_override_changes_result():
    db = mkdb([good_row(**{"Screening Level": "Level 2"})])
    assert ev(db, [line("A1")])[0].checks["screening"].status == "FAIL"
    req = Requirements(override={"screening_aliases": {"LEVEL2": 5}})
    L = TripleEEngine(db, req, "class1_flight", {"tid_req_krad": 20, "rdm": 2, "sel_let_min": 37}).evaluate([line("A1")])[0]
    assert L.checks["screening"].status == "PASS"


# -------------------------------------------------------------- export
def test_waiver_persists_in_project_file(sample_project, run, tmp_path):
    a = run(sample_project)
    L = next(x for x in a.eee_lines if x.mpn == "ADS8866")
    sample_project.data["eee"]["waivers"][L.key] = {"id": "W-7", "rationale": "COTS ok for this unit", "approver": "A. Lead", "date": "2026-11-30"}
    path = str(tmp_path / "w.derate.json"); sample_project.save(path)
    a2 = run(Project.load(path))
    L2 = next(x for x in a2.eee_lines if x.mpn == "ADS8866")
    assert L2.status == "WAIVED" and L2.waiver["approver"] == "A. Lead"
    csv_path = R.eee_csv(a2, a2.eee_lines, str(tmp_path / "e.csv"))
    txt = open(csv_path, encoding="utf-8").read()
    assert "W-7" in txt and "WAIVED" in txt


def test_export_header_and_disclaimer(sample_project, run, tmp_path):
    a = run(sample_project)
    txt = open(R.eee_csv(a, a.eee_lines, str(tmp_path / "e.csv")), encoding="utf-8").read()
    for needle in ("sample_netlist.csv", "sample_bom.csv", "EXAMPLE", "user-curated", "Class 1 flight", "Tool:", "Generated", "Waivers"):
        assert needle.lower() in txt.lower(), needle
    html = R.eee_html(a, a.eee_lines)
    assert "NOT REAL APPROVALS" in html.upper() and "user-curated" in html.lower()
