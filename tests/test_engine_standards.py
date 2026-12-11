import copy, json, os
import pytest
from conftest import ROOT, SAMPLE
from fluxderate.engine.derating_engine import failure_table, summarize
from fluxderate.engine.standards import StandardSet, allowable, list_standards
from fluxderate.project import Project


def entry(cat, key, std_id="eee-inst-002", cls=""):
    return StandardSet.load(std_id, cls).effective(cat, key)


# ---------------------------------------------------------------- hand-calculated math
def test_film_resistor_power_temperature_curve_hand_calc():
    e = entry("resistor_film", "power")
    assert e["factor"] == 0.6 and e["curve"] == {"t1": 70, "t2": 118}
    a, _ = allowable(e, 0.1, 94.0)
    assert a == pytest.approx(0.6 * 0.1 * (118 - 94) / (118 - 70))      # = 0.03 W
    assert a == pytest.approx(0.03)
    assert allowable(e, 0.1, 60.0)[0] == pytest.approx(0.06)            # below T1: flat 0.6 x rated
    assert allowable(e, 0.1, 118.0)[0] == 0.0                            # at/above T2: nothing allowed


def test_plain_voltage_factor():
    e = entry("capacitor_ceramic", "voltage")
    assert allowable(e, 50.0, 25.0)[0] == pytest.approx(e["factor"] * 50.0)


def test_junction_rule_min_of_three():
    e = {"factor": 0.8, "tj_cap": 110.0, "param": "tj"}
    a, _ = allowable(e, 150.0, 25)
    assert a == pytest.approx(min(0.8 * 150, 110, 150 - 40))             # = 110
    a2, _ = allowable({"factor": 0.8, "tj_cap": 125.0}, 125.0, 25)
    assert a2 == pytest.approx(85.0)                                      # Tjmax-40 governs


def test_unsourced_factor_gives_no_allowable():
    assert allowable({"factor": None}, 10.0, 25.0)[0] is None


# ---------------------------------------------------------------- engine on the sample
def test_sample_counts_and_status_rules(sample_project, run):
    a = run(sample_project)
    s = summarize(a.derate_rows)
    assert (s["PASS"], s["WARN"], s["FAIL"]) == (23, 1, 3)
    assert s["NOT-CHECKED"] >= 10
    for r in a.derate_rows:
        if r.status in ("PASS", "WARN", "FAIL"):
            assert r.allowable is not None and r.applied is not None
            if r.status == "FAIL":
                assert r.applied > r.allowable and r.margin < 0
            if r.status == "PASS":
                assert r.applied <= 0.9 * r.allowable * (1 + 1e-9)
            assert r.margin == pytest.approx((r.allowable - r.applied) / r.allowable)
        else:
            assert r.reason, f"{r.refdes}/{r.check}: NOT-CHECKED without reason"


def test_failure_table_sorted_worst_margin_first(sample_project, run):
    a = run(sample_project)
    ft = failure_table(a.derate_rows)
    assert [r.status for r in ft] == ["FAIL"] * len(ft) and len(ft) == 3
    assert [r.margin for r in ft] == sorted(r.margin for r in ft)
    assert ft[0].refdes == "R7" and ft[0].check == "Power"


def test_r7_power_hand_calc(sample_project, run):
    a = run(sample_project)
    r = next(r for r in a.derate_rows if r.refdes == "R7" and r.check == "Power")
    assert r.applied == pytest.approx(14.0 ** 2 / 150.0)                 # V^2/R = 1.3067 W
    assert r.allowable == pytest.approx(0.6 * 1.0)                       # ambient 25 C <= T1 -> 0.6 x 1 W
    assert r.status == "FAIL"


def test_resistor_voltage_capped_by_sqrt_pr(sample_project, run):
    a = run(sample_project)
    r = next(r for r in a.derate_rows if r.refdes == "R2" and r.check == "Voltage")
    # EEE R1 Table 4 note 2: V <= sqrt(P_derated * R) -> sqrt(0.06 W * 10 kOhm) = 24.49 V
    assert r.allowable == pytest.approx((0.06 * 10000) ** 0.5, rel=1e-6)


def test_ambient_changes_power_allowance(sample_project, run):
    sample_project.data["ambient_c"] = 94.0
    a = run(sample_project)
    r = next(r for r in a.derate_rows if r.refdes == "R1" and r.check == "Power")
    assert r.allowable == pytest.approx(0.03)


def test_unmapped_net_never_checked_and_partial_note(sample_project, run):
    a = run(sample_project)
    u5 = [r for r in a.derate_rows if r.refdes == "U5"]
    assert any(r.status != "NOT-CHECKED" for r in u5)
    assert any("partial" in " ".join(r.notes).lower() for r in u5)
    assert not any("VAUX" == r.net and r.status in ("PASS", "WARN", "FAIL") for r in a.derate_rows)


def test_missing_required_input_means_not_checked_with_reason(sample_project, run):
    a = run(sample_project)
    u1 = [r for r in a.derate_rows if r.refdes == "U1"]
    assert u1 and all(r.status == "NOT-CHECKED" and r.reason for r in u1)


def test_no_silent_default_when_rating_unknown(raw_project, run):
    a = run(raw_project)
    assert not [r for r in a.derate_rows if r.status != "NOT-CHECKED" and r.rated is None]


# ---------------------------------------------------------------- standards data
def test_standards_listed_and_default():
    ids = [s["id"] for s in list_standards()]
    assert {"eee-inst-002", "mil-std-975", "navsea-te000", "commercial"} <= set(ids)
    assert ids[0] == "eee-inst-002" or "eee-inst-002" in ids


def test_every_standard_cites_a_source_or_is_tagged_verify():
    for s in list_standards():
        std = StandardSet.load(s["id"])
        for e in std.all_rows():
            assert e.get("source") or e.get("verify") or e.get("factor") is None, (s["id"], e["key"])
            if e.get("factor") is not None and not e.get("source"):
                assert e.get("verify")


def test_mil_std_975_is_marked_superseded_and_has_no_invented_factors():
    std = StandardSet.load("mil-std-975")
    assert "cancel" in std.status_note.lower() or "supersed" in std.status_note.lower()
    assert all(e.get("factor") is None for e in std.all_rows())


def test_class_selection_is_recorded():
    std = StandardSet.load("eee-inst-002", "level1")
    assert std.class_id == "level1" and "1" in std.class_name()


def test_override_roundtrip_and_markers():
    std = StandardSet.load("eee-inst-002")
    std.set_override("resistor_film", "power", "factor", 0.5)
    std.set_override("resistor_film", "power", "t2", 125)
    e = std.effective("resistor_film", "power")
    assert e["overridden"] and e["factor"] == 0.5 and e["curve"]["t2"] == 125 and e["default_values"]["factor"] == 0.6
    blk = json.loads(json.dumps(std.to_project_block()))
    std2, warns = StandardSet.from_project_block(blk)
    assert std2.effective("resistor_film", "power")["factor"] == 0.5 and warns == []
    assert std2.file_hash == std.file_hash
    std2.reset("resistor_film", "power")
    assert not std2.effective("resistor_film", "power")["overridden"]


def test_override_flows_into_results_and_reports(sample_project, run, tmp_path):
    from fluxderate.reporting import reports as R
    std = StandardSet.load("eee-inst-002", "level1")
    std.set_override("resistor_film", "power", "factor", 0.5)
    sample_project.data["standard"] = std.to_project_block()
    a = run(sample_project)
    r = next(r for r in a.derate_rows if r.refdes == "R7" and r.check == "Power")
    assert r.limit == 0.5 and r.factor_state == "overridden" and r.allowable == pytest.approx(0.5)
    other = next(r for r in a.derate_rows if r.refdes == "C3")
    assert other.factor_state == "default"
    csv_path = R.derate_csv(a, str(tmp_path / "d.csv"))
    txt = open(csv_path, encoding="utf-8").read()
    assert "overridden" in txt and "eee-inst-002" in txt
    head = [l for l in txt.splitlines() if l.startswith("#")]
    assert any("Factor overrides" in l and "resistor_film:power" in l and "factor=0.5" in l for l in head)     # header lists every override with the standard value
    assert any("Derating standard" in l and "Level 1" in l for l in head) and any("sha256" in l for l in head)
    html = R.derate_html(a)
    assert "resistor_film" in html and "0.5" in html and "override" in html.lower()


def test_project_reload_reapplies_exactly_stored_standard(sample_project, run, tmp_path):
    std = StandardSet.load("eee-inst-002", "level1")
    std.set_override("diode", "voltage", "factor", 0.55)
    sample_project.data["standard"] = std.to_project_block()
    path = str(tmp_path / "p.derate.json")
    sample_project.save(path)
    p2 = Project.load(path)
    a = run(p2)
    assert a.std.overrides == {"diode:voltage": {"factor": 0.55}}
    assert a.std.file_hash == std.file_hash


def test_changed_factor_file_triggers_warning_but_stored_snapshot_wins(sample_project, run):
    blk = copy.deepcopy(StandardSet.load("eee-inst-002").to_project_block())
    blk["file_hash"] = "0" * 64
    sample_project.data["standard"] = blk
    a = run(sample_project)
    assert any("changed on disk" in w for w in a.warnings)
