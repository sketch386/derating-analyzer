"""Tabs: FMEA, EEE parts, Datasheets, Settings."""
from __future__ import annotations
import csv, os
from typing import Dict, List, Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox, QSplitter, QTableWidgetItem, QTextBrowser, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)
from ..engine.fmea_engine import FmeaGenerator, add_manual_row, color_of, delete_row, edit_row, merge_rows, restore_row
from ..engine.triple_e_engine import group_by_failure, summarize as eee_summary
from ..partsdb import datasheets as dsmod
from ..partsdb.mpn_match import normalize_mpn
from ..partsdb.params import PARAMS
from ..reporting import reports as R
from ..reporting.pdfexport import html_to_pdf
from ..settings import save_settings
from .common import ROW, cell, hint, make_table, selected_rows, set_table

FMEA_BANNER = ("DRAFT generator - the engineer reviews and refines; not a final signed FMEA. "
               "Connectivity can be traced but severity/system consequence need engineer judgment.")


class FmeaTab(QWidget):
    HEAD = ["Status", "Item", "Function", "Failure Mode", "Cause", "Local Effect", "Downstream / System Effect", "S", "O", "D", "RPN", "Recommended Action", "Reviewed", "Reviewer notes", "Key"]
    COLF = {3: "failure_mode", 4: "cause", 5: "local_effect", 6: "downstream_effect", 7: "S", 8: "O", 9: "D", 11: "action", 13: "notes"}

    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        ban = QLabel(FMEA_BANNER); ban.setObjectName("banner"); ban.setWordWrap(True); lay.addWidget(ban)
        self.summary = QLabel(); lay.addWidget(self.summary)
        top = QHBoxLayout()
        self.red = QSpinBox(); self.yel = QSpinBox(); self.sev = QSpinBox()
        for sp, lo, hi in ((self.red, 1, 1000), (self.yel, 1, 1000), (self.sev, 1, 10)):
            sp.setRange(lo, hi)
        top.addWidget(QLabel("RED if RPN ≥")); top.addWidget(self.red); top.addWidget(QLabel("YELLOW if RPN ≥")); top.addWidget(self.yel)
        top.addWidget(QLabel("always flag if S ≥")); top.addWidget(self.sev)
        b = QPushButton("Apply thresholds"); b.clicked.connect(self.apply_thresholds); top.addWidget(b)
        self.class1 = QCheckBox("Class 1 flight weighting (+1 S)"); top.addWidget(self.class1); self.class1.toggled.connect(self.on_class1)
        top.addStretch(1); lay.addLayout(top)
        sc = QHBoxLayout()
        self.sc_nets = QLineEdit(); self.sc_parts = QLineEdit()
        self.sc_nets.setPlaceholderText("safety-critical nets, comma separated (e.g. 3V3, HTR_N)"); self.sc_parts.setPlaceholderText("safety-critical parts, comma separated (e.g. U1, Q1)")
        sc.addWidget(self.sc_nets); sc.addWidget(self.sc_parts)
        b = QPushButton("Apply safety-critical tags"); b.clicked.connect(self.apply_sc); sc.addWidget(b)
        lay.addLayout(sc)
        self.table = make_table(sortable=False)
        self.table.itemChanged.connect(self.on_item)
        lay.addWidget(self.table, 1)
        bl = QHBoxLayout()
        for text, fn in (("Add manual mode…", self.add_manual), ("Delete selected", self.delete_sel), ("Merge selected into first…", self.merge_sel),
                         ("Restore deleted…", self.restore), ("Mark selected reviewed", lambda: self.mark(True)), ("Mark selected unreviewed", lambda: self.mark(False)),
                         ("Accept NEW / removed list", self.commit), ("Preview report", self.preview)):
            bt = QPushButton(text); bt.clicked.connect(fn); bl.addWidget(bt)
        bl.addStretch(1); lay.addLayout(bl)
        be = QHBoxLayout()
        for text, kind in (("Export CSV…", "csv"), ("Export HTML…", "html"), ("Export PDF…", "pdf")):
            bt = QPushButton(text); bt.clicked.connect(lambda _=False, k=kind: self.export(k)); be.addWidget(bt)
        be.addStretch(1); lay.addLayout(be)
        self.res = None
        self._busy = False

    @property
    def block(self) -> dict:
        return self.w.project.data["fmea"]

    def refresh(self):
        a = self.w.a
        self._busy = True
        try:
            res = a.fmea if a else None
            self.res = res
            th = self.block["thresholds"]
            for sp, k in ((self.red, "red"), (self.yel, "yellow"), (self.sev, "sev_flag")):
                sp.setValue(int(th.get(k, sp.value())))
            self.class1.blockSignals(True); self.class1.setChecked(self.block.get("flight_class1_weighting", True)); self.class1.blockSignals(False)
            sc = self.block.get("safety_critical", {})
            self.sc_nets.setText(", ".join(sc.get("nets", []))); self.sc_parts.setText(", ".join(sc.get("parts", [])))
            if not res:
                self.summary.setText("No netlist loaded - the FMEA needs a netlist to trace connectivity.")
                set_table(self.table, self.HEAD, []); return
            c = res.counts()
            self.summary.setText(f"<b>{c['rows']}</b> rows  |  <span style='color:#ff8a8a'><b>RED {c['red']}</b></span>  <span style='color:#ffd966'><b>YELLOW {c['yellow']}</b></span>  "
                                 f"<span style='color:#7fd99a'><b>GREEN {c['green']}</b></span>  |  severity ≥ {th.get('sev_flag', 9)}: {c['sev_flag']}  |  "
                                 f"<b>{c['unreviewed']} UNREVIEWED</b>, {c['reviewed']} reviewed  |  NEW since last accepted: {c['new']}, REMOVED: {c['removed']}")
            rows, colors = [], []
            for r in res.rows:
                st = ("NEW " if r.flag == "NEW" else "") + ("UNREVIEWED" if not r.reviewed else "reviewed") + (" · manual" if r.source == "manual" else "") + (" · edited" if r.edited else "")
                rows.append([st, r.item, r.function, r.failure_mode, r.cause, r.local_effect, r.downstream_effect, r.S, r.O, r.D, r.rpn, r.action, "", r.notes, r.key])
                col = color_of(r, th)
                colors.append(ROW[col])
            set_table(self.table, self.HEAD, rows, colors=colors, editable=list(self.COLF.keys()), widths={5: 280, 6: 380, 4: 220, 3: 200, 11: 220})
            for i, r in enumerate(res.rows):
                it = QTableWidgetItem(); it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                it.setCheckState(Qt.Checked if r.reviewed else Qt.Unchecked)
                self.table.setItem(i, 12, it)
                if not r.reviewed:
                    self.table.item(i, 0).setForeground(Qt.yellow)
        finally:
            self._busy = False

    def rebuild(self):
        a = self.w.a
        a.fmea = a.fmea_gen.build()
        self.w.refresh_fmea_only()

    def on_item(self, item):
        if self._busy or not self.res:
            return
        r, c = item.row(), item.column()
        key = cell(self.table, r, 14)
        if c == 12:
            edit_row(self.block, key, reviewed=item.checkState() == Qt.Checked); self.rebuild(); return
        f = self.COLF.get(c)
        if not f:
            return
        v = item.text()
        if f in ("S", "O", "D"):
            try: v = int(float(v))
            except ValueError: self.rebuild(); return
        edit_row(self.block, key, **{f: v}); self.rebuild()

    def keys_selected(self) -> List[str]:
        return [cell(self.table, r, 14) for r in selected_rows(self.table)]

    def mark(self, val: bool):
        for k in self.keys_selected():
            edit_row(self.block, k, reviewed=val)
        self.rebuild()

    def delete_sel(self):
        for k in self.keys_selected():
            delete_row(self.block, k)
        self.rebuild()

    def merge_sel(self):
        ks = self.keys_selected()
        for k in ks[1:]:
            merge_rows(self.block, k, ks[0])
        self.rebuild()

    def restore(self):
        d = self.block.get("deleted", []) + list(self.block.get("merged", {}))
        if not d:
            QMessageBox.information(self, "Restore", "Nothing deleted or merged."); return
        k, ok = QInputDialog.getItem(self, "Restore row", "Deleted / merged row key:", d, 0, False)
        if ok:
            restore_row(self.block, k); self.rebuild()

    def add_manual(self):
        item, ok = QInputDialog.getText(self, "Manual failure mode", "Item (RefDes / function):")
        if not ok or not item.strip(): return
        mode, ok = QInputDialog.getText(self, "Manual failure mode", "Failure mode:")
        if not ok or not mode.strip(): return
        self.add_manual_row(item.strip(), mode.strip())

    def add_manual_row(self, item: str, mode: str, **kw) -> str:
        k = add_manual_row(self.block, item, mode, **kw); self.rebuild(); return k

    def commit(self):
        self.w.a.fmea_gen.rows = self.w.a.fmea.rows
        self.block["last_keys"] = [r.key for r in self.w.a.fmea.rows if r.source == "auto"]
        self.rebuild()

    def apply_thresholds(self):
        self.block["thresholds"] = {"red": self.red.value(), "yellow": self.yel.value(), "sev_flag": self.sev.value()}
        self.rebuild()

    def on_class1(self, on: bool):
        self.block["flight_class1_weighting"] = bool(on); self.w.recompute()

    def apply_sc(self):
        sp = lambda t: [x.strip() for x in t.split(",") if x.strip()]
        self.block["safety_critical"] = {"nets": sp(self.sc_nets.text()), "parts": sp(self.sc_parts.text())}
        self.w.recompute()

    def preview(self):
        if not self.res: return
        d = QDialog(self); d.setWindowTitle("FMEA report preview"); d.resize(1100, 700); l = QVBoxLayout(d)
        tb = QTextBrowser(); tb.setHtml(R.fmea_html(self.w.a, self.res)); l.addWidget(tb); d.exec()

    def export(self, kind: str):
        p, _ = QFileDialog.getSaveFileName(self, "Export FMEA", "fmea." + kind)
        if p:
            try: self.export_to(p, kind)
            except RuntimeError as e: QMessageBox.warning(self, "Export", str(e))

    def export_to(self, path: str, kind: str):
        a = self.w.a
        if kind == "csv": R.fmea_csv(a, a.fmea, path)
        elif kind == "html": R.write(path, R.fmea_html(a, a.fmea))
        else: html_to_pdf(R.fmea_html(a, a.fmea), path)


class EeeTab(QWidget):
    HEAD = ["Line", "RefDes", "Qty", "MPN", "Manufacturer", "Category", "Status", "APL", "Screening", "AVL", "Radiation", "Reasons", "FFF alternates (suggestion only)", "Waiver"]

    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        lay.addWidget(hint("Compliance CHECKER against YOUR locally curated APL/AVL - not a parts selector and not an approval authority. Works with a BOM alone (no netlist needed)."))
        self.example = QLabel("EXAMPLE DATA LOADED - NOT REAL APPROVALS"); self.example.setObjectName("example"); lay.addWidget(self.example)
        top = QHBoxLayout()
        self.profile = QComboBox(); self.profile.activated.connect(self.on_profile)
        top.addWidget(QLabel("Requirement profile:")); top.addWidget(self.profile, 1)
        b = QPushButton("Import APL/AVL file…"); b.clicked.connect(self.pick_apl); top.addWidget(b)
        b = QPushButton("Import APL folder…"); b.clicked.connect(self.pick_apl_dir); top.addWidget(b)
        b = QPushButton("Load BOM…"); b.clicked.connect(self.pick_bom); top.addWidget(b)
        lay.addLayout(top)
        g = QGroupBox("Mission radiation profile (blank = not entered → rad check is NOT-CHECKED 'requirement not entered'; missing part data = FAIL 'no radiation data')"); f = QHBoxLayout(g)
        self.rad = {}
        for k, label in (("tid_req_krad", "TID req (krad(Si))"), ("rdm", "RDM"), ("sel_let_min", "SEL LET min (MeV·cm²/mg)"), ("seu_required", "SEU/SET refs required (1/0)"), ("eldrs_reject", "Reject ELDRS-sensitive (1/0)")):
            sp = QLineEdit(); sp.setMaximumWidth(80); self.rad[k] = sp
            f.addWidget(QLabel(label)); f.addWidget(sp)
        b = QPushButton("Apply profile"); b.clicked.connect(self.apply_rad); f.addWidget(b)
        lay.addWidget(g)
        self.summary = QLabel(); lay.addWidget(self.summary)
        fl = QHBoxLayout()
        self.filter = QComboBox(); self.filter.addItems(["All", "NON-COMPLIANT", "NOT-CHECKED", "WAIVED", "COMPLIANT"]); self.filter.currentIndexChanged.connect(self.refresh_table)
        self.fail_type = QComboBox(); self.fail_type.currentIndexChanged.connect(self.refresh_table)
        self.search = QLineEdit(); self.search.setPlaceholderText("filter text (MPN, RefDes, reason…)"); self.search.textChanged.connect(self.refresh_table)
        fl.addWidget(QLabel("Status:")); fl.addWidget(self.filter); fl.addWidget(QLabel("Failure type:")); fl.addWidget(self.fail_type, 1); fl.addWidget(self.search, 2)
        lay.addLayout(fl)
        sp = QSplitter(Qt.Vertical)
        self.table = make_table(); sp.addWidget(self.table)
        self.table.itemSelectionChanged.connect(self.on_sel)
        bot = QWidget(); bl = QHBoxLayout(bot); bl.setContentsMargins(0, 0, 0, 0)
        self.drill = QTreeWidget(); self.drill.setHeaderLabels(["Drill-down by failure type"]); bl.addWidget(self.drill, 1)
        g2 = QGroupBox("Selected line - waiver / match confirmation"); f2 = QFormLayout(g2)
        self.detail = QLabel(); self.detail.setWordWrap(True); f2.addRow(self.detail)
        self.wid = QLineEdit(); self.wrat = QLineEdit(); self.wapp = QLineEdit(); self.wdate = QLineEdit()
        f2.addRow("Waiver ID", self.wid); f2.addRow("Rationale", self.wrat); f2.addRow("Approver", self.wapp); f2.addRow("Date (YYYY-MM-DD)", self.wdate)
        hb = QHBoxLayout()
        for text, fn in (("Set waiver", self.set_waiver), ("Clear waiver", self.clear_waiver), ("Confirm suggested APL match", self.confirm_match)):
            bt = QPushButton(text); bt.clicked.connect(fn); hb.addWidget(bt)
        f2.addRow(hb)
        bl.addWidget(g2, 2)
        sp.addWidget(bot)
        lay.addWidget(sp, 1)
        be = QHBoxLayout()
        for text, kind in (("Export CSV…", "csv"), ("Export HTML…", "html"), ("Export PDF…", "pdf")):
            bt = QPushButton(text); bt.clicked.connect(lambda _=False, k=kind: self.export(k)); be.addWidget(bt)
        self.imp = QLabel(); self.imp.setObjectName("hint"); self.imp.setWordWrap(True)
        be.addStretch(1); lay.addLayout(be); lay.addWidget(self.imp)
        self.lines = []; self.vis = []

    def refresh(self):
        a = self.w.a
        self.profile.blockSignals(True)
        self.profile.clear()
        if a and a.requirements:
            for pid, pr in a.requirements.profiles().items():
                self.profile.addItem(pr.get("name", pid), pid)
            self.profile.setCurrentIndex(max(0, self.profile.findData(self.w.project.data["eee"]["profile"])))
        self.profile.blockSignals(False)
        rp = self.w.project.data["eee"].get("rad_profile", {})
        for k, e in self.rad.items():
            e.setText("" if rp.get(k) is None else (str(int(rp[k])) if isinstance(rp[k], bool) else str(rp[k])))
        self.lines = a.eee_lines if a else []
        self.example.setVisible(any(L.is_example for L in self.lines) or self.w.apl_example_loaded())
        self.fail_type.blockSignals(True); cur = self.fail_type.currentText()
        self.fail_type.clear(); self.fail_type.addItem("All")
        self.groups = group_by_failure(self.lines)
        for code in sorted(self.groups):
            self.fail_type.addItem(code)
        i = self.fail_type.findText(cur); self.fail_type.setCurrentIndex(max(0, i)); self.fail_type.blockSignals(False)
        if self.lines:
            s = eee_summary(self.lines)
            self.summary.setText(f"<b>{s['COMPLIANT']} of {s['lines']}</b> BOM lines compliant  |  <b>{s['mpn_COMPLIANT']} of {s['unique_mpns']}</b> unique MPNs compliant  |  "
                                 f"<span style='color:#ff8a8a'>NON-COMPLIANT {s['NON-COMPLIANT']}</span>  NOT-CHECKED {s['NOT-CHECKED']}  <span style='color:#7fb0ff'>WAIVED {s['WAIVED']}</span> (waived ≠ compliant)  |  lines without MPN: {s['no_mpn_lines']}")
        else:
            self.summary.setText("No BOM loaded.")
        self.imp.setText("APL import: " + (" || ".join(r.text().split("\n")[0] for r in a.eee_import_reports) if a and a.eee_import_reports else "nothing imported this session (using the stored database) - set the APL path in Settings or import a file"))
        self.drill.clear()
        for code, ls in sorted(self.groups.items()):
            n = QTreeWidgetItem([f"{code}  ({len(ls)} line(s))"]); self.drill.addTopLevelItem(n)
            for L in ls:
                txt = next((t for c, t in (L.reasons or []) if c == code), "")
                QTreeWidgetItem(n, [f"line {L.line_no}  {L.mpn or '(no MPN)'}  [{','.join(L.refdes)}]  {txt}"])
        self.refresh_table()

    def refresh_table(self):
        sel, ft, q = self.filter.currentText(), self.fail_type.currentText(), self.search.text().lower()
        rows, vis, colors = [], [], []
        for L, r in zip(self.lines, R.eee_rows(self.lines)):
            if sel != "All" and L.status != sel: continue
            if ft not in ("All", "") and L not in self.groups.get(ft, []): continue
            if q and q not in " ".join(str(x) for x in r).lower(): continue
            rows.append(r); vis.append(L); colors.append(ROW.get(L.status))
        self.vis = vis
        set_table(self.table, self.HEAD, rows, colors=colors, widths={11: 420, 13: 260})

    def on_profile(self, _=None):
        self.w.project.data["eee"]["profile"] = self.profile.currentData(); self.w.recompute()

    def apply_rad(self):
        rp = {}
        for k, e in self.rad.items():
            t = e.text().strip()
            if t:
                try: rp[k] = bool(float(t)) if k in ("seu_required", "eldrs_reject") else float(t)
                except ValueError: pass
        rp["label"] = self.w.project.data["eee"].get("rad_profile", {}).get("label", "") or "user-entered"
        self.w.project.data["eee"]["rad_profile"] = rp; self.w.recompute()

    def pick_apl(self):
        p, _ = QFileDialog.getOpenFileName(self, "APL/AVL/FFF file", "", "Tables (*.csv *.xlsx)")
        if p: self.w.settings["apl_path"] = p; self.w.recompute()

    def pick_apl_dir(self):
        p = QFileDialog.getExistingDirectory(self, "Folder with APL/AVL/FFF files")
        if p: self.w.settings["apl_path"] = p; self.w.recompute()

    def pick_bom(self):
        p, _ = QFileDialog.getOpenFileName(self, "BOM", "", "BOM (*.csv *.xlsx *.xls)")
        if p: self.w.project.files["bom"] = p; self.w.recompute()

    def current_line(self):
        rs = selected_rows(self.table)
        return self.vis[rs[0]] if rs and rs[0] < len(self.vis) else None

    def on_sel(self):
        L = self.current_line()
        if not L:
            self.detail.setText(""); return
        w = self.w.project.data["eee"]["waivers"].get(L.key, {})
        self.wid.setText(w.get("id", "")); self.wrat.setText(w.get("rationale", "")); self.wapp.setText(w.get("approver", "")); self.wdate.setText(w.get("date", ""))
        self.detail.setText(f"<b>{L.mpn or '(no MPN)'}</b> [{','.join(L.refdes)}] status {L.status}" + (f"<br>Suggested APL match awaiting confirmation: <b>{L.candidate}</b>" if L.candidate else "")
                            + "<br>" + "<br>".join(f"{c}: {t}" for c, t in L.reasons))

    def set_waiver(self):
        L = self.current_line()
        if L: self.set_waiver_for(L.key, self.wid.text(), self.wrat.text(), self.wapp.text(), self.wdate.text())

    def set_waiver_for(self, key: str, wid: str, rationale: str, approver: str, date: str):
        if not (wid.strip() and rationale.strip() and approver.strip() and date.strip()):
            QMessageBox.warning(self, "Waiver", "A waiver needs an ID, rationale, approver and date.") if self.isVisible() else None
            return False
        self.w.project.data["eee"]["waivers"][key] = {"id": wid, "rationale": rationale, "approver": approver, "date": date}
        self.w.recompute(); return True

    def clear_waiver(self):
        L = self.current_line()
        if L:
            self.w.project.data["eee"]["waivers"].pop(L.key, None); self.w.recompute()

    def confirm_match(self):
        L = self.current_line()
        if L and L.candidate:
            self.w.project.data["eee"]["confirmed_matches"][L.key] = L.candidate; self.w.recompute()

    def export(self, kind: str):
        p, _ = QFileDialog.getSaveFileName(self, "Export EEE compliance", "eee_compliance." + kind)
        if p:
            try: self.export_to(p, kind)
            except RuntimeError as e: QMessageBox.warning(self, "Export", str(e))

    def export_to(self, path: str, kind: str):
        a = self.w.a
        if kind == "csv": R.eee_csv(a, a.eee_lines, path)
        elif kind == "html": R.write(path, R.eee_html(a, a.eee_lines))
        else: html_to_pdf(R.eee_html(a, a.eee_lines), path)


class DatasheetTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        lay.addWidget(hint("Offline only. Put datasheets in the datasheet folder (Settings) named by part number, e.g. TPS54331.pdf. Values read from a PDF are suggestions "
                           "[VERIFY - parsed from datasheet] and are NOT used until you confirm them."))
        self.root = QLabel(); self.root.setObjectName("hint"); lay.addWidget(self.root)
        g = QGroupBox("Coverage"); gl = QVBoxLayout(g)
        self.label = QLabel(); self.bar = QProgressBar(); gl.addWidget(self.label); gl.addWidget(self.bar)
        self.cov = make_table(); gl.addWidget(self.cov)
        hb = QHBoxLayout()
        for text, fn in (("Rescan datasheet folder", self.rescan), ("Export missing MPNs CSV…", self.export_missing), ("Export coverage CSV…", self.export_cov),
                         ("Confirm suggested file for selected…", self.confirm_file), ("Enter values for selected part…", self.enter_values)):
            bt = QPushButton(text); bt.clicked.connect(fn); hb.addWidget(bt)
        hb.addStretch(1); gl.addLayout(hb)
        lay.addWidget(g, 2)
        g2 = QGroupBox("Parsed values awaiting your confirmation"); l2 = QVBoxLayout(g2)
        self.unc = make_table(); l2.addWidget(self.unc)
        hb = QHBoxLayout()
        for text, fn in (("Confirm selected values", self.confirm_sel), ("Reject (delete) selected values", self.reject_sel)):
            bt = QPushButton(text); bt.clicked.connect(fn); hb.addWidget(bt)
        hb.addStretch(1); l2.addLayout(hb)
        lay.addWidget(g2, 2)
        self.urows = []

    def refresh(self):
        a = self.w.a
        self.root.setText("Datasheet folder: " + (self.w.settings.get("datasheet_root") or "(not set)") + ("" if os.path.isdir(self.w.settings.get("datasheet_root", "")) else "   - FOLDER NOT FOUND"))
        if not a:
            return
        cov = [c for c in a.coverage if c.mpn]
        found = sum(1 for c in cov if c.status == "found")
        self.label.setText(R.coverage_summary(a) + (f"   ({sum(1 for c in a.coverage if c.status == 'needs_confirmation')} match(es) need confirmation)" if any(c.status == 'needs_confirmation' for c in a.coverage) else ""))
        self.bar.setMaximum(max(1, len(cov))); self.bar.setValue(found)
        rows = R.coverage_rows(a)
        colors = [None if r[2] == "found" else ("#5a4a14" if "confirmation" in r[2] else "#5c1f24") for r in rows]
        set_table(self.cov, ["MPN", "RefDes", "Status", "File", "Match level", "Parse status", "Unconfirmed values"], rows, colors=colors, widths={3: 380})
        self.urows = self.w.db.unconfirmed_parsed()
        set_table(self.unc, ["MPN", "Parameter", "Value", "Unit", "Page", "Confidence", "Snippet (from the PDF)", "Tag"],
                  [[u["mpn"], u["param"], u["value"], u["unit"], u["page"], u["confidence"], u["snippet"], "[VERIFY - parsed from datasheet]"] for u in self.urows], editable=[2],
                  colors=["#5a4a14"] * len(self.urows), widths={6: 520})

    def rescan(self):
        self.w.recompute()

    def export_missing(self):
        p, _ = QFileDialog.getSaveFileName(self, "Missing MPNs", "datasheets_missing.csv")
        if p: R.coverage_csv(self.w.a, p, missing_only=True)

    def export_cov(self):
        p, _ = QFileDialog.getSaveFileName(self, "Coverage", "datasheet_coverage.csv")
        if p: R.coverage_csv(self.w.a, p)

    def confirm_sel(self):
        who = self.w.settings.get("reviewer_name") or self.w.project.data.get("reviewer") or "user"
        for r in selected_rows(self.unc):
            u = self.urows[r]
            try: v = float(cell(self.unc, r, 2))
            except ValueError: v = None
            self.w.db.confirm_param(u["mpn"], u["param"], "parsed_datasheet", who, v)
        self.w.recompute()

    def reject_sel(self):
        for r in selected_rows(self.unc):
            u = self.urows[r]
            self.w.db.con.execute("DELETE FROM param_values WHERE mpn_norm=? AND param=? AND source='parsed_datasheet'", (normalize_mpn(u["mpn"]), u["param"]))
        self.w.db.con.commit(); self.w.recompute()

    def selected_cov_mpn(self) -> str:
        rs = selected_rows(self.cov)
        return cell(self.cov, rs[0], 0) if rs else ""

    def confirm_file(self):
        mpn = self.selected_cov_mpn()
        m = next((c for c in self.w.a.coverage if c.mpn == mpn and c.status == "needs_confirmation"), None)
        if m:
            self.w.project.data["datasheet_confirmed"][mpn] = m.path; self.w.recompute()

    def enter_values(self):
        mpn = self.selected_cov_mpn()
        if not mpn or mpn == "(no MPN)":
            return
        ManualValuesDialog(self, self.w, mpn).exec()


class ManualValuesDialog(QDialog):
    """Manual entry of abs-max ratings for one MPN: saved in the project, optionally also in the global parts DB."""
    def __init__(self, parent, win, mpn: str):
        super().__init__(parent)
        self.w, self.mpn = win, mpn
        self.setWindowTitle(f"Manual ratings - {mpn}"); self.resize(560, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(hint("Enter datasheet absolute-maximum values. Blank = unknown (the related check stays NOT-CHECKED)."))
        self.t = make_table(sortable=False)
        lay.addWidget(self.t)
        key = normalize_mpn(mpn)
        cur = win.project.data["part_params"].get(key, {})
        names = list(PARAMS.keys())
        set_table(self.t, ["Parameter", "Description", "Unit", "Value"], [[p, PARAMS[p][1], PARAMS[p][0], cur.get(p, {}).get("value", "")] for p in names], editable=[3])
        self.names = names
        self.glob = QCheckBox("Also add to the GLOBAL parts DB (manual_entry, reusable in other projects)"); lay.addWidget(self.glob)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel); bb.accepted.connect(self.accept); bb.rejected.connect(self.reject); lay.addWidget(bb)

    def values(self) -> Dict[str, float]:
        out = {}
        for r, p in enumerate(self.names):
            t = cell(self.t, r, 3).strip()
            if t:
                try: out[p] = float(t)
                except ValueError: pass
        return out

    def accept(self):
        save_manual_values(self.w, self.mpn, self.values(), self.glob.isChecked())
        super().accept()
        self.w.recompute()


def save_manual_values(win, mpn: str, values: Dict[str, float], to_global: bool = False) -> None:
    key = normalize_mpn(mpn)
    pp = win.project.data["part_params"].setdefault(key, {})
    for p, v in values.items():
        pp[p] = {"value": v, "unit": PARAMS.get(p, ("", ""))[0], "note": "manual entry"}
        if to_global:
            win.db.set_param(mpn, p, v, "manual_entry", confirmed=True, confirmed_by=win.settings.get("reviewer_name") or "user")


class SettingsTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        g = QGroupBox("Settings (stored locally in your user folder)"); f = QFormLayout(g)
        self.fields = {}
        for k, label, folder in (("datasheet_root", "Datasheet root folder", True), ("parts_db_path", "Parts database (SQLite file)", False), ("apl_path", "APL/AVL/FFF file or folder", True)):
            le = QLineEdit(); self.fields[k] = le
            b = QPushButton("Browse…"); b.clicked.connect(lambda _=False, kk=k, fo=folder: self.browse(kk, fo))
            f.addRow(label, self._h(le, b))
        self.rev = QLineEdit(); f.addRow("Reviewer name (recorded on confirmations)", self.rev)
        lay.addWidget(g)
        hb = QHBoxLayout()
        for text, fn, o in (("Save settings", self.save, "primary"), ("Import parts CSV into DB…", self.imp_csv, ""), ("Export parts DB to CSV…", self.exp_csv, "")):
            bt = QPushButton(text)
            if o: bt.setObjectName(o)
            bt.clicked.connect(fn); hb.addWidget(bt)
        hb.addStretch(1); lay.addLayout(hb)
        lay.addWidget(hint("No network features exist in this application: no updates, no telemetry, no downloads. Everything stays on this computer."))
        lay.addStretch(1)

    @staticmethod
    def _h(*ws):
        w = QWidget(); h = QHBoxLayout(w); h.setContentsMargins(0, 0, 0, 0)
        for x in ws: h.addWidget(x)
        return w

    def refresh(self):
        for k, le in self.fields.items():
            le.setText(self.w.settings.get(k, ""))
        self.rev.setText(self.w.settings.get("reviewer_name", ""))

    def browse(self, key: str, folder: bool):
        p = QFileDialog.getExistingDirectory(self, key) if folder and key != "apl_path" else (QFileDialog.getOpenFileName(self, key)[0] if key != "apl_path" else QFileDialog.getExistingDirectory(self, key))
        if p: self.fields[key].setText(p)

    def save(self):
        for k, le in self.fields.items():
            self.w.settings[k] = le.text().strip()
        self.w.settings["reviewer_name"] = self.rev.text().strip()
        try:
            save_settings(self.w.settings)
        except OSError as e:
            QMessageBox.warning(self, "Settings", str(e)); return
        self.w.reopen_db()
        self.w.recompute()

    def imp_csv(self):
        p, _ = QFileDialog.getOpenFileName(self, "Parts CSV", "", "CSV (*.csv)")
        if p:
            n = self.w.db.import_params_csv(p)
            QMessageBox.information(self, "Import", f"{n} value(s) imported (source: manual_entry).")
            self.w.recompute()

    def exp_csv(self):
        p, _ = QFileDialog.getSaveFileName(self, "Export parts", "parts_db.csv")
        if p:
            self.w.db.export_params_csv(p)
