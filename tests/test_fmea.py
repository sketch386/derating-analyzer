import csv, copy, io, json, os
import pytest
from conftest import SAMPLE
from fluxderate.engine.fmea_engine import (FmeaDefaults, add_manual_row, color_of, delete_row, edit_row, merge_rows, restore_row)
from fluxderate.project import Project
from fluxderate.reporting import reports as R


def rows_by_key(a):
    return {r.key: r for r in a.fmea.rows}


def find(a, item, mode_prefix):
    return [r for r in a.fmea.rows if r.item.startswith(item) and r.mode_id.startswith(mode_prefix)]


# ---------------------------------------------------------------- enumeration
def test_failure_modes_enumerated_per_component_type(sample_project, run):
    a = run(sample_project)
    kinds = {r.mode_id.split(".")[0] for r in a.fmea.rows}
    assert {"capacitor", "resistor", "diode", "transistor", "regulator", "connector", "opamp", "rail"} <= kinds or len(kinds) >= 6
    modes = {r.mode_id for r in a.fmea.rows}
    assert any("short" in m for m in modes) and any("open" in m for m in modes) and any("drift" in m for m in modes)
    assert any("overstress" in m for m in modes)
    assert any(m.startswith("regulator.") for m in modes)
    assert any(m.startswith("connector.") for m in modes)
    assert len(a.fmea.rows) == 121


def test_every_row_has_required_columns_and_unique_stable_key(sample_project, run):
    a = run(sample_project)
    keys = [r.key for r in a.fmea.rows]
    assert len(keys) == len(set(keys))
    a2 = run(sample_project)
    assert keys == [r.key for r in a2.fmea.rows] or set(keys) == {r.key for r in a2.fmea.rows}
    for r in a.fmea.rows:
        assert r.item and r.failure_mode and r.local_effect and 1 <= r.S <= 10 and 1 <= r.O <= 10 and 1 <= r.D <= 10 and r.rationale


def test_overstress_rows_linked_to_derating_failures(sample_project, run):
    a = run(sample_project)
    r7 = next(r for r in a.fmea.rows if r.item.startswith("R7") and r.mode_id.endswith("overstress"))
    base = next(r for r in a.fmea.rows if r.item.startswith("R3") and r.mode_id.endswith("drift"))
    assert "derating FAIL" in r7.cause
    assert "default S/O/D 7/4/6" in r7.rationale and "+3 occurrence" in r7.rationale and r7.O == 7


# ---------------------------------------------------------------- propagation on the sample chain
def test_propagation_buck_chain_to_adc(sample_project, run):
    a = run(sample_project)
    r = next(r for r in a.fmea.rows if r.key == "3V3|rail.short_gnd|")
    d = r.downstream_effect
    assert "U3" in d and "1V5" in d and "U2" in d                        # 3V3 collapse -> reference U3 -> 1V5 -> ADC U2 (supply AND Vref)
    assert "loses its reference" in d
    assert "inferred from topology - engineer to confirm" in d


def test_propagation_regulator_overvoltage_reaches_adc(sample_project, run):
    a = run(sample_project)
    r = next(r for r in a.fmea.rows if r.key.startswith("U1|regulator.stuck_high"))
    assert "14" in r.local_effect and "U2" in r.downstream_effect and "Vcc_max" in r.downstream_effect
    assert r.S >= 9


def test_propagation_open_fb_resistor_drives_output_high(sample_project, run):
    a = run(sample_project)
    r = next(r for r in a.fmea.rows if r.key.startswith("R1|resistor.open"))
    assert "regulator drives output high" in r.local_effect and "U2" in r.downstream_effect


def test_class1_and_safety_critical_raise_severity(sample_project, run):
    a = run(sample_project)
    r = next(r for r in a.fmea.rows if r.key.startswith("D1|diode.short"))
    assert "default S/O/D 7/4/5" in r.rationale and r.S == 9 and "+2 severity" in r.rationale
    p2 = copy.deepcopy(sample_project)
    p2.data["fmea"]["flight_class1_weighting"] = False
    p2.data["fmea"]["safety_critical"] = {"nets": [], "parts": []}
    b = run(p2)
    r2 = next(r for r in b.fmea.rows if r.key == r.key and r.key.startswith("D1|diode.short"))
    assert r2.S < r.S


def test_user_tagged_safety_critical_part(sample_project, run):
    p = copy.deepcopy(sample_project)
    p.data["fmea"]["safety_critical"] = {"nets": [], "parts": ["R3"]}
    a = run(p)
    base = run(sample_project)
    k = next(r.key for r in a.fmea.rows if r.item.startswith("R3"))
    assert rows_by_key(a)[k].S >= rows_by_key(base)[k].S and rows_by_key(a)[k].safety_critical


# ---------------------------------------------------------------- RPN math / sorting / colors
def test_rpn_is_s_times_o_times_d_and_sorted_descending(sample_project, run):
    a = run(sample_project)
    assert all(r.rpn == r.S * r.O * r.D for r in a.fmea.rows)
    rp = [r.rpn for r in a.fmea.rows]
    assert rp == sorted(rp, reverse=True)


def test_color_thresholds_and_severity_always_flagged(sample_project, run):
    a = run(sample_project)
    th = {"red": 200, "yellow": 100, "sev_flag": 9}
    r = a.fmea.rows[0]
    class X:   # tiny stand-in rows
        def __init__(s, S, O, D): s.S, s.O, s.D = S, O, D
        rpn = property(lambda s: s.S * s.O * s.D)
    assert color_of(X(5, 8, 5), th) == "red" and color_of(X(5, 5, 5), th) == "yellow" and color_of(X(2, 3, 3), th) == "green"
    assert color_of(X(9, 1, 1), th) == "red"                              # S >= 9 is always flagged
    assert color_of(X(8, 1, 1), th) == "green"
    th2 = {"red": 50, "yellow": 20, "sev_flag": 10}
    assert color_of(X(5, 5, 5), th2) == "red"


def test_threshold_change_is_stored_and_changes_counts(sample_project, run):
    base = run(sample_project).fmea.counts()
    sample_project.data["fmea"]["thresholds"] = {"red": 400, "yellow": 300, "sev_flag": 10}
    c = run(sample_project).fmea.counts()
    n_s10 = sum(1 for r in run(sample_project).fmea.rows if r.S >= 10)
    assert c["red"] < base["red"] and c["sev_flag"] == n_s10


def test_defaults_file_has_rationale_for_every_mode():
    d = FmeaDefaults()
    raw = json.load(open(os.path.join(os.path.dirname(__file__), "..", "fluxderate", "data", "fmea_defaults.json"), encoding="utf-8"))
    modes = raw.get("modes", raw)
    for mid, m in modes.items():
        if mid.startswith("_") or not isinstance(m, dict):
            continue
        assert m.get("rationale") and all(1 <= m[k] <= 10 for k in ("S", "O", "D")), mid


# ---------------------------------------------------------------- human in the loop / persistence
def test_edit_survives_regenerate_and_save_load(sample_project, run, tmp_path):
    a = run(sample_project)
    key = a.fmea.rows[5].key
    edit_row(sample_project.data["fmea"], key, S=3, O=2, D=2, notes="reviewed by LR", reviewed=True, action="add TVS")
    a2 = run(sample_project)
    r = rows_by_key(a2)[key]
    assert (r.S, r.O, r.D, r.rpn) == (3, 2, 2, 12) and r.reviewed and r.notes == "reviewed by LR" and r.action == "add TVS"
    path = str(tmp_path / "f.derate.json"); sample_project.save(path)
    r3 = rows_by_key(run(Project.load(path)))[key]
    assert (r3.S, r3.O, r3.D) == (3, 2, 2) and r3.reviewed


def test_unreviewed_flag_and_counts(sample_project, run):
    a = run(sample_project)
    c = a.fmea.counts()
    assert c["unreviewed"] == c["rows"] and c["reviewed"] == 0
    edit_row(sample_project.data["fmea"], a.fmea.rows[0].key, reviewed=True)
    c2 = run(sample_project).fmea.counts()
    assert c2["reviewed"] == 1 and c2["unreviewed"] == c["rows"] - 1


def test_manual_rows_delete_merge_restore(sample_project, run):
    blk = sample_project.data["fmea"]
    k = add_manual_row(blk, "J1 shell", "Corrosion of connector shell", S=6, O=2, D=7, cause="humidity")
    a = run(sample_project)
    m = rows_by_key(a)[k]
    assert m.source == "manual" and m.rpn == 84
    keys = [r.key for r in a.fmea.rows if r.source == "auto"]
    delete_row(blk, keys[0]); merge_rows(blk, keys[1], keys[2])
    b = run(sample_project)
    bk = rows_by_key(b)
    assert keys[0] not in bk and keys[1] not in bk and keys[2] in bk and "merged" in bk[keys[2]].notes
    restore_row(blk, keys[0]); restore_row(blk, keys[1])
    c = run(sample_project)
    assert keys[0] in rows_by_key(c) and keys[1] in rows_by_key(c)
    delete_row(blk, k)
    assert k not in rows_by_key(run(sample_project))


def test_new_and_removed_rows_shown_after_netlist_change(sample_project, run, tmp_path):
    a = run(sample_project)
    gen = a.fmea_gen
    gen.rows = a.fmea.rows
    sample_project.data["fmea"]["last_keys"] = [r.key for r in a.fmea.rows if r.source == "auto"]
    # engineer deletes a part from the netlist
    lines = open(sample_project.files["netlist"]).read().splitlines()
    new = [l for l in lines if ",C6," not in l]
    nl = tmp_path / "n2.csv"; nl.write_text("\n".join(new) + "\n")
    sample_project.files["netlist"] = str(nl)
    b = run(sample_project)
    assert any(k.startswith("C6|") for k in b.fmea.removed_keys)
    sample_project.data["fmea"]["last_keys"] = [r.key for r in a.fmea.rows if r.source == "auto" and not r.key.startswith("C6|")]
    c = run(sample_project)
    assert c.fmea.counts()["removed"] == 0
    sample_project.data["fmea"]["last_keys"] = [r.key for r in a.fmea.rows if r.source == "auto" and not r.key.startswith("C5|")]
    d = run(sample_project)
    assert any(r.flag == "NEW" and r.key.startswith("C5|") for r in d.fmea.rows) or d.fmea.new_keys


# ---------------------------------------------------------------- export
def test_csv_export_contains_audit_header_and_columns(sample_project, run, tmp_path):
    a = run(sample_project)
    path = R.fmea_csv(a, a.fmea, str(tmp_path / "f.csv"))
    txt = open(path, encoding="utf-8").read()
    for needle in ("DRAFT generator", "sample_netlist.csv", "sha256", "EEE-INST-002", "Level 1", "Factor overrides", "Parts DB", "Severity", "RED if", "Tool:", "Generated",
                   "Reviewed", "Unreviewed", "not a final signed FMEA"):
        assert needle.lower() in txt.lower(), needle
    data = [l for l in txt.splitlines() if not l.startswith("#")]
    hdr = next(csv.reader([data[0]]))
    for col in ("Item/Component", "Function", "Failure Mode", "Failure Cause", "Local Effect", "Downstream/System Effect", "Severity", "Occurrence", "Detection", "RPN",
                "Recommended Action", "Reviewed", "Reviewer notes"):
        assert col in hdr, col


def test_html_and_pdf_export(sample_project, run, tmp_path):
    from fluxderate.reporting.pdfexport import html_to_pdf
    a = run(sample_project)
    html = R.fmea_html(a, a.fmea)
    assert "DRAFT generator" in html and "UNREVIEWED" in html.upper() and "inferred from topology" in html
    out = html_to_pdf(html, str(tmp_path / "f.pdf"))
    assert open(out, "rb").read(5) == b"%PDF-" and os.path.getsize(out) > 5000
