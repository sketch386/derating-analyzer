"""GUI (offscreen), CLI and the offline guard."""
import json, os, re, subprocess, sys
import pytest
from conftest import ROOT, SAMPLE, make_settings

PKGS = [os.path.join(ROOT, "fluxderate"), os.path.join(ROOT, "derate_cli")]
NET_PATTERNS = [r"^\s*(import|from)\s+(socket|ssl|urllib\w*|http\.client|http\.server|httplib|requests|httpx|aiohttp|ftplib|smtplib|poplib|imaplib|telnetlib|xmlrpc\w*|"
                r"webbrowser|websocket\w*|websockets|paramiko|boto3|selectors)\b", r"\bQtNetwork\b", r"\bQNetwork\w*", r"\bQDesktopServices\b", r"\burlopen\b",
                r"\bQWebEngine\w*", r"\bsubprocess\b.*\b(curl|wget|ping)\b", r"https?://(?!www\.w3\.org)"]


def py_files():
    for base in PKGS:
        for dp, _dn, fn in os.walk(base):
            for f in fn:
                if f.endswith(".py"):
                    yield os.path.join(dp, f)


# ----------------------------------------------------------------------------- offline guard
def test_no_network_imports_or_usage_anywhere_in_the_codebase():
    hits = []
    for path in py_files():
        for n, line in enumerate(open(path, encoding="utf-8"), 1):
            code = line.split("#", 1)[0]
            for pat in NET_PATTERNS:
                if re.search(pat, code):
                    hits.append(f"{os.path.relpath(path, ROOT)}:{n}: {line.strip()}")
    assert not hits, "network usage found:\n" + "\n".join(hits)


def test_no_excel_export_leftovers():
    """Excel is INPUT only (BOM via openpyxl). No workbook writing, no export templates."""
    bad = re.compile(r"xlsx_export|Export Excel|export[-_ ]column|worksheet template|Workbook\(\)|\.save\(.*xlsx|to_excel|xlsxwriter", re.I)
    hits = []
    for base in (os.path.join(ROOT, "fluxderate"), os.path.join(ROOT, "derate_cli"), os.path.join(ROOT, "tests"), ROOT):
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d not in ("__pycache__", ".git", "docs", "tests") or base.endswith("tests")]
            for f in fn:
                p = os.path.join(dp, f)
                if f.endswith((".py", ".md", ".json", ".txt")) and "test_gui_cli_offline" not in f and "derating-analyzer-venv" not in p and dp.count(os.sep) - base.count(os.sep) < 4:
                    for n, l in enumerate(open(p, encoding="utf-8", errors="ignore"), 1):
                        if bad.search(l) and not (f == "test_parsers.py"):
                            hits.append(f"{os.path.relpath(p, ROOT)}:{n}: {l.strip()}")
    assert not hits, "\n".join(hits)


def test_dependencies_are_only_the_documented_ones():
    allowed = {"PySide6", "yaml", "pdfplumber", "pypdf", "openpyxl", "xlrd", "reportlab", "pytest"}
    third = set()
    for path in py_files():
        for line in open(path, encoding="utf-8"):
            m = re.match(r"^\s*(?:from\s+([A-Za-z_]\w*)[\w.]*\s+import\b|import\s+([A-Za-z_]\w*))", line)
            if m:
                third.add(m.group(1) or m.group(2))
    std = set(sys.stdlib_module_names) | {"fluxderate", "derate_cli", "conftest"}
    unknown = {t for t in third if t not in std and t not in allowed}
    assert not unknown, unknown


# ----------------------------------------------------------------------------- CLI
def run_cli(*args):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", FLUXDERATE_SETTINGS=os.path.join(ROOT, "tests", "_none.json"))
    return subprocess.run([sys.executable, "-m", "derate_cli", *args], cwd=ROOT, capture_output=True, text=True, env=env, timeout=120)


def test_cli_full_pipeline_writes_reports(tmp_path):
    out = tmp_path / "out"
    r = run_cli("--project", os.path.join(SAMPLE, "sample.derate.json"), "--datasheet-root", os.path.join(SAMPLE, "datasheets"),
                "--apl", os.path.join(SAMPLE, "apl_example"), "--db", str(tmp_path / "p.sqlite"), "--out", str(out))
    assert r.returncode == 0, r.stderr
    for f in ("derating_results.csv", "derating_report.html", "derating_report.pdf", "unmapped_nets.csv", "datasheet_coverage.csv", "datasheets_missing.csv", "inputs_form.csv",
              "fmea.csv", "fmea.html", "fmea.pdf", "eee_compliance.csv", "eee_compliance.html", "eee_compliance.pdf"):
        assert (out / f).is_file() and (out / f).stat().st_size > 200, f
    assert "VAUX" in (out / "unmapped_nets.csv").read_text()
    assert "UNMAPPED nets" in r.stdout and '"FAIL": 3' in r.stdout


def test_cli_from_raw_files_without_project(tmp_path):
    r = run_cli("--netlist", os.path.join(SAMPLE, "sample_netlist.csv"), "--bom", os.path.join(SAMPLE, "sample_bom.csv"), "--rails", os.path.join(SAMPLE, "rails.yaml"),
                "--standard", "commercial", "--db", str(tmp_path / "p.sqlite"), "--out", str(tmp_path / "o"), "--no-pdf", "--save-project", str(tmp_path / "x.derate.json"))
    assert r.returncode == 0, r.stderr
    proj = json.load(open(tmp_path / "x.derate.json"))
    assert proj["standard"]["id"] == "commercial"
    assert not (tmp_path / "o" / "fmea.pdf").exists()


def test_cli_requires_inputs():
    assert run_cli().returncode == 2


# ----------------------------------------------------------------------------- GUI
@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from fluxderate.gui.common import apply_theme
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    return app


@pytest.fixture
def win(qapp):
    from fluxderate.gui.main_window import MainWindow
    from fluxderate.partsdb.db import PartsDB
    from fluxderate.project import Project
    os.environ["FLUXDERATE_DEBUG"] = "1"
    w = MainWindow(Project.load(os.path.join(SAMPLE, "sample.derate.json")), make_settings(), PartsDB(":memory:"))
    w.show()
    yield w
    w.close()


def test_gui_builds_all_tabs_and_status_bar(win):
    assert win.tabs.count() == 9
    names = [win.tabs.tabText(i) for i in range(win.tabs.count())]
    assert any("FMEA" in n for n in names) and any("EEE" in n for n in names) and any("Factors" in n for n in names)
    assert "UNMAPPED nets: 1" in win.lbl_unmapped.text()
    assert "PASS 23" in win.lbl_derate.text() and "FAIL 3" in win.lbl_derate.text()
    assert "2 of 10 parts have local datasheets" in win.lbl_ds.text()
    assert win.t_fmea.table.rowCount() == 121
    assert win.t_derate.fail.rowCount() == 3


def test_gui_fmea_banner_text(win):
    from fluxderate.gui.tabs_b import FMEA_BANNER
    assert FMEA_BANNER == ("DRAFT generator - the engineer reviews and refines; not a final signed FMEA. "
                           "Connectivity can be traced but severity/system consequence need engineer judgment.")


def test_gui_define_rail_for_unmapped_net_updates_status(win):
    win.project.set_rail("VAUX", 3.3)
    win.recompute()
    assert "UNMAPPED nets: 0" in win.lbl_unmapped.text()


def test_gui_confirm_inferred_rail_via_rails_tab(win):
    p = win.project
    p.data["rails"] = [r for r in p.data["rails"] if r["net"] != "3V3"]
    win.recompute()
    assert [n for n, _ in win.t_rails._props] == ["3V3"]
    win.t_rails.confirm_net("3V3")
    assert any(r["net"] == "3V3" and r["source"] == "confirmed_inference" for r in p.data["rails"])
    assert win.t_rails._props == []


def test_gui_inputs_form_apply_value(win):
    win.t_inputs.only.setChecked(False)
    before = len(win.a.form.blocking())
    win.t_inputs.apply_value("part:REF3015AIDBZR:Vcc_max", 6.0)
    assert len(win.a.form.blocking()) == before - 1


def test_gui_standard_and_class_dropdown_and_factor_override(win):
    win.change_standard("commercial", "")
    assert win.a.std.id == "commercial" and win.project.data["standard"]["id"] == "commercial"
    win.change_standard("eee-inst-002", "level1")
    win.t_factors.set_override("resistor_film", "power", "factor", 0.5)
    assert win.a.std.overrides == {"resistor_film:power": {"factor": 0.5}}
    r7 = next(r for r in win.a.derate_rows if r.refdes == "R7" and r.check == "Power")
    assert r7.factor_state == "overridden"
    rows = [i for i in range(win.t_factors.table.rowCount()) if win.t_factors.table.item(i, 8).text().startswith("OVERRIDDEN")]
    assert len(rows) == 1                                                         # visible "overridden" marker
    win.t_factors.reset_all()
    assert win.a.std.overrides == {}


def test_gui_factor_cell_edit_creates_override(win):
    t = win.t_factors
    r = next(i for i in range(t.table.rowCount()) if t.table.item(i, 0).text().lower().startswith("resistor") and t.table.item(i, 1).text() == "Power")
    t.table.item(r, 3).setText("0.55")
    assert win.a.std.overrides.get("resistor_film:power", {}).get("factor") == 0.55


def test_gui_fmea_edit_review_and_persist(win, tmp_path):
    t = win.t_fmea
    key = win.a.fmea.rows[3].key
    base_unrev = win.a.fmea.counts()["unreviewed"]
    find = lambda: next(i for i in range(t.table.rowCount()) if t.table.item(i, 14).text() == key)   # rows re-sort by RPN after every edit
    for col in (7, 8, 9):                                   # S, O, D
        t.table.item(find(), col).setText("2")
    r = next(r for r in win.a.fmea.rows if r.key == key)
    assert (r.S, r.O, r.D, r.rpn) == (2, 2, 2, 8)
    row = next(i for i in range(t.table.rowCount()) if t.table.item(i, 14).text() == key)
    from PySide6.QtCore import Qt
    t.table.item(row, 12).setCheckState(Qt.Checked)
    assert win.a.fmea.counts()["unreviewed"] == base_unrev - 1
    path = str(tmp_path / "g.derate.json"); win.save_project(path)
    saved = json.load(open(path))
    assert saved["fmea"]["edits"][key]["reviewed"] is True and saved["fmea"]["edits"][key]["S"] == 2
    k = t.add_manual_row("J1 shell", "Corrosion")
    assert any(r.key == k for r in win.a.fmea.rows)


def test_gui_eee_waiver_and_confirm_match(win):
    t = win.t_eee
    L = next(x for x in win.a.eee_lines if x.mpn == "TPS54331DR")
    assert L.candidate == "TPS54331"
    win.project.data["eee"]["confirmed_matches"]["TPS54331DR"] = "TPS54331"
    win.recompute()
    L = next(x for x in win.a.eee_lines if x.mpn == "TPS54331DR")
    assert L.checks["apl"].status == "PASS"
    ads = next(x for x in win.a.eee_lines if x.mpn == "ADS8866")
    assert t.set_waiver_for(ads.key, "W-1", "COTS acceptable", "Lead", "2026-12-01") is True
    assert next(x for x in win.a.eee_lines if x.mpn == "ADS8866").status == "WAIVED"
    assert "WAIVED 1" in t.summary.text()
    assert "EXAMPLE DATA" in t.example.text() and not t.example.isHidden()


def test_gui_rad_profile_apply(win):
    t = win.t_eee
    for k, e in t.rad.items():
        e.setText("")
    t.rad["tid_req_krad"].setText("10"); t.rad["rdm"].setText("2")
    t.apply_rad()
    assert win.project.data["eee"]["rad_profile"]["tid_req_krad"] == 10.0


def test_gui_datasheet_panel_confirm_parsed_values(win):
    t = win.t_ds
    assert len(t.urows) == 8 and win.t_ds.bar.value() == 2 and win.t_ds.bar.maximum() == 10
    t.unc.selectAll(); t.confirm_sel()
    assert win.db.unconfirmed_parsed() == []
    assert len(win.db.get_params("BSS138")) > 0


def test_gui_drop_import_classifies_files(win, tmp_path):
    from fluxderate.project import Project
    win.project = Project()
    win.recompute()
    done = win.t_project.import_paths([os.path.join(SAMPLE, "sample_netlist.csv"), os.path.join(SAMPLE, "sample_bom.csv"), os.path.join(SAMPLE, "rails.yaml")])
    assert [d.split(":")[0] for d in done] == ["netlist", "bom", "rails"]
    assert win.a.netlist is not None and len(win.a.unmapped) >= 1 and win.project.rail_map().rails


def test_gui_eee_works_with_bom_alone(win):
    from fluxderate.project import Project
    win.project = Project(); win.project.files["bom"] = os.path.join(SAMPLE, "sample_bom.csv")
    win.recompute()
    assert win.a.netlist is None and win.t_eee.table.rowCount() == 28
    assert "no netlist" in win.lbl_derate.text()


def test_gui_exports(win, tmp_path):
    for tab, names in ((win.t_derate, ("d.csv", "d.html", "d.pdf")), (win.t_fmea, ("f.csv", "f.html", "f.pdf")), (win.t_eee, ("e.csv", "e.html", "e.pdf"))):
        for n in names:
            p = str(tmp_path / n)
            tab.export_to(p, n.split(".")[1])
            assert os.path.getsize(p) > 500


def test_gui_dialogs_construct_and_accept(win):
    from fluxderate.gui.tabs_a import PinRoleDialog
    from fluxderate.gui.tabs_b import ManualValuesDialog
    d = ManualValuesDialog(win.t_ds, win, "OPA277UA")
    r = d.names.index("Vcm_max")
    d.t.item(r, 3).setText("4.0")
    d.glob.setChecked(True)
    d.accept()
    assert win.project.data["part_params"]["OPA277UA"]["Vcm_max"]["value"] == 4.0
    assert any(x["source"] == "manual_entry" and x["param"] == "Vcm_max" for x in win.db.get_params("OPA277UA"))
    pd = PinRoleDialog(win.t_inputs, win, "U1")
    pd.combos[0][1].setCurrentText("supply_pos")
    pd.accept()
    assert win.project.data["pin_roles"]["U1"][pd.combos[0][0]] == "supply_pos"


def test_offline_guard_scanner_detects_violations(tmp_path):
    bad = "import socket\nfrom urllib.request import urlopen\nx = 'https://example.com'\n"
    hits = [pat for pat in NET_PATTERNS for line in bad.splitlines() if re.search(pat, line)]
    assert len(hits) >= 3
