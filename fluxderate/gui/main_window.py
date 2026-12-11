"""Main window: wires the tabs to one Project + one Analysis. All logic lives in the GUI-free modules."""
from __future__ import annotations
import os, sys
from typing import Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMainWindow, QMessageBox, QStatusBar, QTabWidget
from .. import __version__
from ..analysis import Analysis
from ..engine.derating_engine import summarize as derate_summary
from ..engine.standards import StandardSet
from ..engine.triple_e_engine import summarize as eee_summary
from ..partsdb.db import PartsDB
from ..project import Project
from ..settings import load_settings
from .common import apply_theme
from .tabs_a import DeratingTab, FactorsTab, InputsTab, ProjectTab, RailsTab
from .tabs_b import DatasheetTab, EeeTab, FmeaTab, SettingsTab


class MainWindow(QMainWindow):
    def __init__(self, project: Optional[Project] = None, settings: Optional[dict] = None, db: Optional[PartsDB] = None):
        super().__init__()
        self.setWindowTitle(f"Flux Derate Analyzer {__version__} - derating, FMEA and EEE parts (offline)")
        self.resize(1480, 900)
        self.settings = settings if settings is not None else load_settings()
        self.db = db or PartsDB(self.settings["parts_db_path"])
        self.project = project or Project()
        self.a: Optional[Analysis] = None
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.t_project, self.t_rails, self.t_inputs = ProjectTab(self), RailsTab(self), InputsTab(self)
        self.t_derate, self.t_factors, self.t_fmea = DeratingTab(self), FactorsTab(self), FmeaTab(self)
        self.t_eee, self.t_ds, self.t_settings = EeeTab(self), DatasheetTab(self), SettingsTab(self)
        for t, n in ((self.t_project, "Project / Import"), (self.t_rails, "Rails & Unmapped"), (self.t_inputs, "Inputs form"), (self.t_derate, "Derating"),
                     (self.t_factors, "Factors"), (self.t_fmea, "FMEA (draft)"), (self.t_eee, "EEE Parts"), (self.t_ds, "Datasheets"), (self.t_settings, "Settings")):
            self.tabs.addTab(t, n)
        self.sb = QStatusBar(); self.setStatusBar(self.sb)
        self.lbl_unmapped = QLabel(); self.lbl_derate = QLabel(); self.lbl_ds = QLabel(); self.lbl_eee = QLabel()
        for l in (self.lbl_unmapped, self.lbl_derate, self.lbl_eee, self.lbl_ds):
            self.sb.addPermanentWidget(l)
        self.tabs_all = [self.t_project, self.t_rails, self.t_inputs, self.t_derate, self.t_factors, self.t_fmea, self.t_eee, self.t_ds, self.t_settings]
        self.recompute()

    # ---- core
    def recompute(self, *_):
        self.a = Analysis(self.project, self.settings, db=self.db)
        try:
            self.a.run()
        except Exception as e:                      # never crash the window on bad input
            self.a.warnings.append(f"Analysis error: {type(e).__name__}: {e}")
            if os.environ.get("FLUXDERATE_DEBUG"):
                raise
        self.refresh_all()

    def refresh_all(self):
        for t in self.tabs_all:
            t.refresh()
        self.update_status()

    def refresh_fmea_only(self):
        self.t_fmea.refresh(); self.update_status()

    def update_status(self):
        a = self.a
        if not a:
            return
        n = len(a.unmapped)
        self.lbl_unmapped.setText(f"  UNMAPPED nets: {n}  ")
        self.lbl_unmapped.setStyleSheet("background:#5c1f24; color:white; border-radius:4px; padding:2px 8px;" if n else "background:#1b4129; color:white; border-radius:4px; padding:2px 8px;")
        if a.netlist is not None:
            s = derate_summary(a.derate_rows)
            self.lbl_derate.setText(f"  PASS {s['PASS']} · WARN {s['WARN']} · FAIL {s['FAIL']} · NOT-CHECKED {s['NOT-CHECKED']}  ")
        else:
            self.lbl_derate.setText("  derating: no netlist  ")
        if a.eee_lines:
            e = eee_summary(a.eee_lines); self.lbl_eee.setText(f"  EEE {e['COMPLIANT']} of {e['lines']} compliant  ")
        else:
            self.lbl_eee.setText("  EEE: no BOM  ")
        from ..reporting.reports import coverage_summary
        self.lbl_ds.setText("  " + coverage_summary(a) + "  ")
        self.sb.showMessage(f"{len(a.form.blocking())} required input(s) missing" + (f" | {len(a.warnings)} message(s)" if a.warnings else ""))

    def change_standard(self, std_id: str, class_id: str = ""):
        cur = self.project.data.get("standard") or {}
        if cur.get("id") == std_id and class_id:           # class change within the same standard: keep overrides
            std = StandardSet.load(std_id, class_id, cur.get("overrides"))
        else:
            std = StandardSet.load(std_id, class_id)
        self.project.data["standard"] = std.to_project_block()
        self.recompute()

    def apl_example_loaded(self) -> bool:
        try:
            return bool(self.db.con.execute("SELECT 1 FROM apl WHERE is_example=1 LIMIT 1").fetchone())
        except Exception:
            return False

    def reopen_db(self):
        try:
            self.db.close()
        except Exception:
            pass
        self.db = PartsDB(self.settings["parts_db_path"])

    # ---- project io
    def load_project(self, path: str):
        try:
            self.project = Project.load(path)
        except Exception as e:
            QMessageBox.warning(self, "Open project", f"{type(e).__name__}: {e}"); return
        self.recompute()

    def save_project(self, path: str):
        try:
            self.project.save(path)
            self.sb.showMessage("Saved " + path, 5000)
        except OSError as e:
            QMessageBox.warning(self, "Save project", str(e))


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    app = QApplication.instance() or QApplication(argv)
    apply_theme(app)
    proj = None
    if len(argv) > 1 and os.path.isfile(argv[1]) and argv[1].lower().endswith(".json"):
        proj = Project.load(argv[1])
    w = MainWindow(proj)
    w.show()
    return app.exec()
