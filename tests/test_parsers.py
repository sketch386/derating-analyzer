import os
from conftest import SAMPLE
from fluxderate.parser.netlist_parser import parse_netlist_text, parse_netlist, detect_format
from fluxderate.parser.bom_parser import detect_columns, expand_refdes, parse_bom
from fluxderate.parser.sniff import sniff_kind

PROTEL = """[
U1
SOIC8
TPS54331
]
[
R1
0603
10k
]
(
VIN
U1-2
R1-1
)
(
FB
U1-5
R1-2
)
"""

TELESIS = """$PACKAGES
SOIC8 ! TPS54331 ; U1
0603 ! 10k ; R1
$NETS
VIN ; U1.2 R1.1
FB ; U1.5 R1.2
$END
"""

CSV = "Net,RefDes,Pin,PinName\nVIN,U1,2,VIN\nVIN,R1,1,1\nFB,U1,5,FB\nFB,R1,2,2\n"


def test_protel_parse():
    nl = parse_netlist_text(PROTEL)
    assert set(nl.nets) == {"VIN", "FB"}
    assert {p.refdes for p in nl.nets["VIN"]} == {"U1", "R1"}


def test_telesis_parse():
    nl = parse_netlist_text(TELESIS)
    assert {p.refdes for p in nl.nets["FB"]} == {"U1", "R1"}


def test_csv_parse_has_pin_names():
    nl = parse_netlist_text(CSV)
    pn = {(p.refdes, p.pin): p.pin_name for ps in nl.nets.values() for p in ps}
    assert pn[("U1", "5")] == "FB"


def test_sample_netlist_loads():
    nl = parse_netlist(os.path.join(SAMPLE, "sample_netlist.csv"))
    assert "Vbus_in" in nl.nets and "VAUX" in nl.nets


def test_bom_column_detection_variants():
    for hdr, want in ((["Part Number", "Designator", "Qty", "Manufacturer", "Description"], {"mpn", "refdes", "quantity", "manufacturer", "description"}),
                      (["Manufacturer Part Number", "Reference", "Quantity", "MFR", "Comment"], {"mpn", "refdes", "quantity"}),
                      (["Comment", "RefDes", "Description"], {"comment", "refdes", "description"})):
        det = detect_columns(hdr)
        assert want <= set(det), (hdr, det)


def test_expand_refdes():
    assert expand_refdes("R1-R3, C5") == ["R1", "R2", "R3", "C5"]


def test_sniff_kinds():
    assert sniff_kind(os.path.join(SAMPLE, "sample_netlist.csv")) == "netlist"
    assert sniff_kind(os.path.join(SAMPLE, "sample_bom.csv")) == "bom"
    assert sniff_kind(os.path.join(SAMPLE, "rails.yaml")) == "rails"
    assert sniff_kind(os.path.join(SAMPLE, "sample.derate.json")) == "project"


def test_bom_mpn_taken_from_comment_when_no_mpn_column():
    from fluxderate.parser.bom_parser import parse_bom_rows
    lines, _cols, _w = parse_bom_rows(["Comment", "RefDes", "Description"], [["TPS54331DR", "U1", "IC BUCK 3A"], ["10k", "R1", "RES 10k 1%"]])
    by = {l.refdes[0]: l for l in lines}
    assert by["U1"].mpn == "TPS54331DR"
    assert by["R1"].mpn == ""          # a bare value is not an MPN


def test_bom_xlsx_variant(tmp_path):
    import pytest
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["Manufacturer Part Number", "Designator", "Qty", "Manufacturer"])
    ws.append(["SS34", "D1, D2", 2, "Example Mfr B"])
    f = tmp_path / "bom.xlsx"; wb.save(f)
    lines, cols, _w = parse_bom(str(f))
    assert lines[0].mpn == "SS34" and lines[0].refdes == ["D1", "D2"] and lines[0].quantity == 2
