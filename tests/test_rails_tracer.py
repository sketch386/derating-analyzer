import copy
import pytest
from conftest import SAMPLE
from fluxderate.rails.railmap import Rail, RailMap
from fluxderate.rails.suggester import suggest_net, suggest_rails
from fluxderate.tracer.pins import classify_pin_name
from fluxderate.formgen.forms import apply_item


# ------------------------------------------------------------------ rail map / suggestions
def test_wildcard_and_alias():
    rm = RailMap([Rail("VBUS*", 28.0, "BUS"), Rail("3V3", 3.3, "P3V3", aliases=["VDD_3V3", "+3.3V"])])
    assert rm.voltage_of("VBUS_A").voltage == 28.0
    assert rm.voltage_of("VDD_3V3").voltage == 3.3
    assert rm.voltage_of("+3.3V").voltage == 3.3
    assert rm.voltage_of("OTHER") is None


def test_yaml_and_csv_roundtrip(tmp_path):
    rm = RailMap([Rail("A", 5.0, "X", vmin=4.5, vmax=5.5, aliases=["A2"], notes="n")])
    rm2 = RailMap.from_yaml(rm.to_yaml())
    assert rm2.rails[0].vmax == 5.5 and rm2.rails[0].aliases == ["A2"]
    rm3 = RailMap.from_csv(rm.to_csv())
    assert rm3.rails[0].voltage == 5.0 and rm3.rails[0].vmin == 4.5


@pytest.mark.parametrize("net,volt", [("3V3", 3.3), ("+5V", 5.0), ("1V8", 1.8), ("12V", 12.0), ("V5N", -5.0)])
def test_suggester_gives_voltage_for_explicit_names(net, volt):
    s = suggest_net(net)
    assert s is not None and s.voltage == pytest.approx(volt)


@pytest.mark.parametrize("net", ["Vbus", "V_IN", "VBUS_A", "VIN", "VOUT"])
def test_ambiguous_names_get_no_voltage_guess(net):
    s = suggest_net(net)
    assert s is None or s.voltage is None


def test_suggestions_are_never_applied_silently():
    rm = RailMap()
    sugg = suggest_rails(["3V3", "VBUS", "SIGNAL_A"], rm)
    assert rm.rails == []                      # suggest_rails must not mutate the map
    assert {s.net for s in sugg} >= {"3V3", "VBUS"}
    assert all(s.net != "SIGNAL_A" for s in sugg)


def test_pin_name_roles():
    assert classify_pin_name("VCC") == "supply_pos"
    assert classify_pin_name("GND") == "gnd"
    assert classify_pin_name("FB") == "fb"


# ------------------------------------------------------------------ unmapped
def test_unmapped_net_is_flagged(raw_project, run):
    a = run(raw_project)
    assert [u.net for u in a.unmapped] == ["VAUX"] or "VAUX" in [u.net for u in a.unmapped]
    u = next(u for u in a.unmapped if u.net == "VAUX")
    assert any(rd == "U5" for rd, *_ in u.pins)
    assert u.inferred_voltage is None          # no guess for an ambiguous name
    # nothing is evaluated against it
    assert not [r for r in a.derate_rows if r.net == "VAUX" and r.status in ("PASS", "WARN", "FAIL")]


def test_defining_the_rail_clears_unmapped(raw_project, run):
    raw_project.set_rail("VAUX", 3.3)
    a = run(raw_project)
    assert all(u.net != "VAUX" for u in a.unmapped)


# ------------------------------------------------------------------ topology inference
def _strip(project, nets):
    p = copy.deepcopy(project)
    p.data["rails"] = [r for r in p.data["rails"] if r["net"] not in nets]
    return p


def test_regulator_output_does_not_inherit_input_rail(sample_project, run):
    a = run(_strip(sample_project, ["3V3", "1V5"]))
    nv = a.topo.net_voltage("3V3")
    assert nv is None or nv.lo != 14.0 and nv.hi != 14.0           # 12V bus input must NOT be copied to the 3V3 output
    assert "3V3" in a.topo.proposals


def test_fb_divider_estimate_3v328(sample_project, run):
    a = run(_strip(sample_project, ["3V3", "1V5"]))
    pr = a.topo.proposals["3V3"]
    # Vout = Vref*(1 + Rtop/Rbot) = 0.8*(1+31.6k/10k) = 3.328 V
    assert pr.voltage == pytest.approx(0.8 * (1 + 31.6 / 10), rel=1e-6)
    assert pr.confidence != "defined"


def test_proposals_are_not_used_by_strict_engine(sample_project, run):
    a = run(_strip(sample_project, ["3V3", "1V5"]))
    rows = [r for r in a.derate_rows if r.net.endswith("3V3") and r.status in ("PASS", "WARN", "FAIL")]
    assert rows == []                                   # unconfirmed inference -> NOT-CHECKED, not silently evaluated
    assert any(r.status == "NOT-CHECKED" for r in a.derate_rows if "3V3" in r.net)


def test_confirming_a_proposal_enables_checks(sample_project, run):
    p = _strip(sample_project, ["3V3", "1V5"])
    a = run(p)
    pr = a.topo.proposals["3V3"]
    p.set_rail("3V3", pr.voltage, source="confirmed_inference")
    a2 = run(p)
    assert any(r.net.endswith("3V3") and r.status in ("PASS", "WARN") for r in a2.derate_rows)


def test_opamp_nets_bounded_by_its_supplies(sample_project, run):
    a = run(sample_project)
    nv = a.topo.net_voltage("AMP_OUT")
    assert (nv.lo, nv.hi) == (-5.0, 5.0)
    assert nv.basis == "tracer-inferred"
    adc_in = a.topo.net_voltage("ADC_IN")             # traced through the series resistor
    assert (adc_in.lo, adc_in.hi) == (-5.0, 5.0)


def test_buck_switch_node_swings_to_vin(sample_project, run):
    a = run(sample_project)
    sw = a.topo.net_voltage("SW1")
    assert sw.lo == 0.0 and sw.hi == pytest.approx(14.0)


def test_digital_net_traced_through_series_resistor_has_single_domain(sample_project, run):
    a = run(sample_project)
    assert a.topo.net_voltage("SPI_CS").hi == pytest.approx(3.328)


def test_external_interface_nets_are_marked_external(sample_project, run):
    a = run(sample_project)
    assert a.topo.is_external("SENS_IN")
    assert a.topo.net_voltage("SENS_IN") is None


def test_form_has_four_categories_and_blocks_unknowns(sample_project, run):
    a = run(sample_project)
    cats = {i.category for i in a.form.items}
    assert cats == {"Power Rails", "External Interfaces", "Analog Signal Bounds", "Component Absolute Maximums"}
    need = {i.id for i in a.form.blocking()}
    assert "rail:VAUX" in need and "ext:SENS_IN:max" in need
    assert all(i.value is None for i in a.form.blocking())          # never defaulted


def test_form_apply_item_unblocks(sample_project, run):
    a = run(sample_project)
    it = next(i for i in a.form.items if i.id == "rail:VAUX")
    apply_item(sample_project, it, 3.3)
    a2 = run(sample_project)
    assert "rail:VAUX" not in {i.id for i in a2.form.blocking()}
    assert all(u.net != "VAUX" for u in a2.unmapped)


def test_form_is_schematic_specific(raw_project, run):
    raw_project.files["netlist"] = ""
    a = run(raw_project)
    assert a.form.items == []                                       # no netlist -> nothing to ask


# ------------------------------------------------------------------ domain boundaries (mini netlists)
def _mini(netlist_csv, bom_csv, rails, tmp_path):
    from fluxderate.project import Project
    (tmp_path / "n.csv").write_text(netlist_csv); (tmp_path / "b.csv").write_text(bom_csv)
    p = Project(); p.files.update({"netlist": str(tmp_path / "n.csv"), "bom": str(tmp_path / "b.csv")})
    for n, v in rails.items():
        p.set_rail(n, v)
    return p


def test_level_shifter_is_a_domain_boundary(tmp_path, run):
    nl = ("Net,RefDes,Pin,PinName\nV3,U7,1,VCCA\nV18,U7,2,VCCB\nGND,U7,3,GND\nA_SIG,U7,4,A1\nB_SIG,U7,5,B1\n"
          "A_SIG,U8,1,IO\nB_SIG,U9,1,IO\nV3,U8,2,VCC\nV18,U9,2,VCC\nGND,U8,3,GND\nGND,U9,3,GND\n")
    bom = "RefDes,MPN,Description\nU7,TXB0101,level shifter\nU8,XYZ123,mcu\nU9,XYZ456,fpga\n"
    a = run(_mini(nl, bom, {"V3": 3.3, "V18": 1.8, "GND": 0}, tmp_path))
    assert a.topo.net_voltage("A_SIG").hi == pytest.approx(3.3)
    assert a.topo.net_voltage("B_SIG").hi == pytest.approx(1.8)


def test_ldo_output_not_assumed_equal_to_input(tmp_path, run):
    nl = ("Net,RefDes,Pin,PinName\nV5,U1,1,VIN\nV5,U1,2,EN\nGND,U1,3,GND\nVLDO,U1,4,VOUT\nVLDO,U2,1,VCC\nGND,U2,2,GND\n")
    bom = "RefDes,MPN,Description\nU1,AMS1117-3.3,ldo\nU2,XYZ123,mcu\n"
    a = run(_mini(nl, bom, {"V5": 5.0, "GND": 0}, tmp_path))
    nv = a.topo.net_voltage("VLDO")
    assert nv is None                                  # not defined, and certainly not the 5 V input
    pr = a.topo.proposals["VLDO"]
    assert pr.voltage == pytest.approx(3.3) and pr.confidence != "defined"      # proposal from the fixed-output part number, needs confirmation
    assert any(u.net == "VLDO" for u in a.unmapped)
