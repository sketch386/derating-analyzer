"""Tabs: Project, Rails, Inputs, Derating, Factors."""
from __future__ import annotations
import os
from typing import Dict, List, Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QTableWidgetItem, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QSplitter, QTextEdit, QVBoxLayout, QWidget)
from ..engine.derating_engine import failure_table, summarize
from ..engine.standards import StandardSet, list_standards
from ..formgen.forms import apply_item
from ..parser.bom_parser import FIELDS, detect_columns, read_table
from ..parser.sniff import sniff_kind
from ..rails.railmap import Rail, RailMap
from ..rails.suggester import suggest_rails
from ..reporting import reports as R
from ..reporting.pdfexport import html_to_pdf
from ..tracer.pins import ROLES
from .common import DropZone, ROW, cell, hint, make_table, selected_rows, set_table


def _row(*widgets) -> QHBoxLayout:
    h = QHBoxLayout()
    for w in widgets:
        h.addWidget(w)
    return h


class ProjectTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        self.drop = DropZone()
        self.drop.files_dropped.connect(self.on_drop)
        lay.addWidget(self.drop)
        g = QGroupBox("Project files"); f = QFormLayout(g)
        self.paths: Dict[str, QLineEdit] = {}
        for key, label in (("netlist", "Netlist (Protel/Altium .NET, Telesis, CSV)"), ("bom", "BOM (CSV / .xlsx)"), ("rails", "Rail definition file (YAML / CSV)"),
                           ("pin_names", "Pin names CSV (optional, RefDes,Pin,PinName)")):
            le = QLineEdit(); le.setReadOnly(True)
            b = QPushButton("Browse…"); b.clicked.connect(lambda _=False, k=key: self.browse(k))
            c = QPushButton("Clear"); c.clicked.connect(lambda _=False, k=key: self.clear(k))
            self.paths[key] = le
            f.addRow(label, _row(le, b, c))
        lay.addWidget(g)
        g2 = QGroupBox("Project settings"); f2 = QFormLayout(g2)
        self.name = QLineEdit(); self.reviewer = QLineEdit()
        self.ambient = QDoubleSpinBox(); self.ambient.setRange(-100, 400); self.ambient.setSuffix(" °C")
        self.warn = QDoubleSpinBox(); self.warn.setRange(0.1, 1.0); self.warn.setSingleStep(0.05)
        for wdg in (self.name, self.reviewer):
            wdg.editingFinished.connect(self.save_fields)
        self.ambient.editingFinished.connect(self.save_fields); self.warn.editingFinished.connect(self.save_fields)
        f2.addRow("Project name", self.name); f2.addRow("Reviewer", self.reviewer)
        f2.addRow("Ambient temperature (for temperature derating)", self.ambient)
        f2.addRow("WARN when applied > this fraction of allowable", self.warn)
        lay.addWidget(g2)
        btns = QHBoxLayout()
        for text, fn, obj in (("Open project…", self.open_project, ""), ("Save project", self.save_project, ""), ("Save project as…", self.save_as, ""),
                              ("Map BOM columns…", self.map_bom, ""), ("Run analysis", self.w.recompute, "primary")):
            b = QPushButton(text)
            if obj: b.setObjectName(obj)
            b.clicked.connect(fn); btns.addWidget(b)
        btns.addStretch(1)
        lay.addLayout(btns)
        self.warnings = QTextEdit(); self.warnings.setReadOnly(True); self.warnings.setMaximumHeight(110)
        lay.addWidget(QLabel("Messages")); lay.addWidget(self.warnings)
        lay.addStretch(1)

    def refresh(self):
        d = self.w.project.data
        for k, le in self.paths.items():
            le.setText(d["files"].get(k, ""))
        self.name.setText(d.get("name", "")); self.reviewer.setText(d.get("reviewer", ""))
        self.ambient.setValue(d["ambient_c"]); self.warn.setValue(d["warn_fraction"])
        a = self.w.a
        self.warnings.setPlainText("\n".join(a.warnings) if a and a.warnings else "No messages.")

    def save_fields(self):
        d = self.w.project.data
        d["name"], d["reviewer"] = self.name.text(), self.reviewer.text()
        d["ambient_c"], d["warn_fraction"] = self.ambient.value(), self.warn.value()

    def on_drop(self, paths: List[str]):
        self.import_paths(paths)

    def import_paths(self, paths: List[str]) -> List[str]:
        done = []
        for p in paths:
            kind = sniff_kind(p)
            if kind == "project":
                self.w.load_project(p); done.append(f"project: {p}"); continue
            if kind in ("netlist", "bom", "pin_names"):
                self.w.project.files[kind] = p
            elif kind == "rails":
                try:
                    rm = RailMap.load(p)
                    cur = self.w.project.rail_map()
                    for r in rm.rails:
                        cur.add(r)
                    self.w.project.set_rail_map(cur); self.w.project.files["rails"] = p
                except Exception as e:
                    QMessageBox.warning(self, "Rail file", str(e)); continue
            elif kind == "apl":
                self.w.settings["apl_path"] = p
            else:
                QMessageBox.information(self, "Unknown file", f"Could not tell what '{os.path.basename(p)}' is."); continue
            done.append(f"{kind}: {p}")
        self.w.recompute()
        return done

    def browse(self, key: str):
        p, _ = QFileDialog.getOpenFileName(self, "Select " + key, os.path.dirname(self.w.project.files.get(key, "")) or "")
        if p:
            self.import_paths([p]) if key != "pin_names" else (self.w.project.files.__setitem__("pin_names", p), self.w.recompute())

    def clear(self, key: str):
        self.w.project.files[key] = ""
        self.w.recompute()

    def open_project(self):
        p, _ = QFileDialog.getOpenFileName(self, "Open project", "", "Derating project (*.derate.json *.json)")
        if p:
            self.w.load_project(p)

    def save_project(self):
        self.save_fields()
        if not self.w.project.path:
            return self.save_as()
        self.w.save_project(self.w.project.path)

    def save_as(self):
        p, _ = QFileDialog.getSaveFileName(self, "Save project", "project.derate.json", "Derating project (*.derate.json)")
        if p:
            self.w.save_project(p)

    def map_bom(self):
        f = self.w.project.files.get("bom")
        if not f or not os.path.isfile(f):
            QMessageBox.information(self, "BOM", "Load a BOM first."); return
        hdr, _rows = read_table(f)
        det = detect_columns(hdr)
        dlg = QDialog(self); dlg.setWindowTitle("Map BOM columns"); lay = QFormLayout(dlg)
        combos = {}
        cur = self.w.project.data.get("bom_mapping", {})
        for fld in FIELDS:
            cb = QComboBox(); cb.addItem("(none)")
            cb.addItems(hdr)
            idx = None
            if fld in cur and cur[fld] in hdr: idx = hdr.index(cur[fld]) + 1
            elif fld in det: idx = det[fld] + 1
            cb.setCurrentIndex(idx or 0)
            combos[fld] = cb; lay.addRow(fld, cb)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel); bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject); lay.addRow(bb)
        if dlg.exec():
            self.w.project.data["bom_mapping"] = {k: (c.currentText() if c.currentIndex() > 0 else "") for k, c in combos.items()}
            self.w.recompute()


class RailsTab(QWidget):
    HEAD = ["Net / pattern", "Voltage (V)", "Domain", "Min (V)", "Max (V)", "Aliases (;)", "Notes", "Source"]

    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        lay.addWidget(hint("Rail definitions: netlists carry no electrical meaning - the engineer states each rail's voltage. Wildcards (VBUS*) and aliases are supported. "
                           "Suggestions and tracer proposals are NEVER applied until you accept them."))
        sp = QSplitter(Qt.Vertical)
        g1 = QGroupBox("Rail definitions (editable)"); l1 = QVBoxLayout(g1)
        self.table = make_table(sortable=False)
        l1.addWidget(self.table)
        b = QHBoxLayout()
        for text, fn, o in (("Add rail", self.add_row, ""), ("Delete selected", self.del_rows, ""), ("Apply table & re-run", self.apply_table, "primary"),
                            ("Import YAML/CSV…", self.import_file, ""), ("Export YAML…", lambda: self.export("yaml"), ""), ("Export CSV…", lambda: self.export("csv"), "")):
            bt = QPushButton(text)
            if o: bt.setObjectName(o)
            bt.clicked.connect(fn); b.addWidget(bt)
        b.addStretch(1); l1.addLayout(b)
        sp.addWidget(g1)
        g2 = QGroupBox("Suggestions from net names (you must accept them)"); l2 = QVBoxLayout(g2)
        self.sugg = make_table()
        l2.addWidget(self.sugg)
        bs = QPushButton("Accept selected suggestions as rails"); bs.clicked.connect(self.accept_suggestions)
        l2.addWidget(bs)
        sp.addWidget(g2)
        g3 = QGroupBox("Tracer proposals - regulator outputs inferred from topology (confirm to use)"); l3 = QVBoxLayout(g3)
        self.prop = make_table()
        l3.addWidget(self.prop)
        bp = QPushButton("Confirm selected proposals as rails"); bp.clicked.connect(self.confirm_proposals)
        l3.addWidget(bp)
        sp.addWidget(g3)
        g4 = QGroupBox("UNMAPPED nets - on power pins, no rail defined (not checked)"); l4 = QVBoxLayout(g4)
        self.unm = make_table()
        l4.addWidget(self.unm)
        bu = QPushButton("Define rail for selected…"); bu.clicked.connect(self.define_selected)
        l4.addWidget(bu)
        sp.addWidget(g4)
        lay.addWidget(sp, 1)

    # ---- data
    def refresh(self):
        rm = self.w.project.rail_map()
        set_table(self.table, self.HEAD, [[r.net, r.voltage, r.domain, r.vmin, r.vmax, ";".join(r.aliases), r.notes, r.source] for r in rm.rails], editable=range(7))
        a = self.w.a
        nets = list(a.netlist.nets) if a and a.netlist else []
        sg = suggest_rails(nets, rm)
        self._sugg = sg
        set_table(self.sugg, ["Net", "Suggested V", "Confidence", "Reason"], [[s.net, s.voltage, s.confidence, s.reason] for s in sg],
                  colors=[None if s.confidence in ("high", "medium") else "#383c44" for s in sg])
        props = [(n, p) for n, p in (a.topo.proposals.items() if a and a.topo else []) if p.voltage is not None and rm.voltage_of(n) is None]
        self._props = props
        set_table(self.prop, ["Net", "Proposed V", "Source", "Confidence", "Detail"], [[n, p.voltage, p.source, p.confidence, p.detail] for n, p in props],
                  colors=["#5a4a14"] * len(props))
        um = a.unmapped if a else []
        self._um = um
        set_table(self.unm, ["Net", "Components / pins", "Reason", "Tracer proposal", "Name suggestion"], R.unmapped_rows(a) if a else [], colors=["#5c1f24"] * len(um))

    def add_row(self):
        n = self.table.rowCount(); self.table.insertRow(n)
        for j in range(len(self.HEAD)):
            it = QTableWidgetItem("" if j else "NEWNET"); self.table.setItem(n, j, it)
            if j == 7: it.setFlags(it.flags() & ~Qt.ItemIsEditable)

    def del_rows(self):
        for r in reversed(selected_rows(self.table)):
            self.table.removeRow(r)

    def table_to_map(self) -> RailMap:
        items = []
        for r in range(self.table.rowCount()):
            net = cell(self.table, r, 0).strip()
            if not net: continue
            items.append({"net": net, "voltage": cell(self.table, r, 1) or None, "domain": cell(self.table, r, 2), "min": cell(self.table, r, 3) or None,
                          "max": cell(self.table, r, 4) or None, "aliases": [x for x in cell(self.table, r, 5).split(";") if x.strip()], "notes": cell(self.table, r, 6),
                          "source": cell(self.table, r, 7) or "user"})
        return RailMap.from_list(items)

    def apply_table(self):
        try:
            rm = self.table_to_map()
        except ValueError as e:
            QMessageBox.warning(self, "Rails", str(e)); return
        self.w.project.set_rail_map(rm)
        self.w.recompute()

    def import_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Import rails", "", "Rails (*.yaml *.yml *.csv)")
        if p:
            self.import_path(p)

    def import_path(self, p: str):
        try:
            rm = RailMap.load(p)
        except Exception as e:
            QMessageBox.warning(self, "Import rails", str(e)); return
        cur = self.w.project.rail_map()
        for r in rm.rails:
            cur.add(r)
        self.w.project.set_rail_map(cur); self.w.project.files["rails"] = p
        self.w.recompute()

    def export(self, kind: str):
        p, _ = QFileDialog.getSaveFileName(self, "Export rails", "rails." + ("yaml" if kind == "yaml" else "csv"))
        if p:
            try:
                self.w.project.rail_map().save(p)
            except Exception as e:
                QMessageBox.warning(self, "Export rails", str(e))

    def accept_suggestions(self):
        rows = selected_rows(self.sugg)
        rm = self.w.project.rail_map()
        for r in rows:
            net = cell(self.sugg, r, 0)
            s = next((x for x in self._sugg if x.net == net), None)
            if not s: continue
            v = s.voltage
            if v is None:
                v, ok = QInputDialog.getDouble(self, "Define rail", f"Voltage of net '{net}' (V):", 0.0, -1000, 1000, 3)
                if not ok: continue
            rm.add(s.to_rail(v))
        self.w.project.set_rail_map(rm); self.w.recompute()

    def accept_suggestion_net(self, net: str, voltage: Optional[float] = None):
        s = next(x for x in self._sugg if x.net == net)
        rm = self.w.project.rail_map(); rm.add(s.to_rail(voltage)); self.w.project.set_rail_map(rm); self.w.recompute()

    def confirm_proposals(self):
        for r in selected_rows(self.prop):
            self.confirm_net(cell(self.prop, r, 0), recompute=False)
        self.w.recompute()

    def confirm_net(self, net: str, recompute: bool = True):
        p = self.w.a.topo.proposals.get(net)
        if p and p.voltage is not None:
            self.w.project.set_rail(net, p.voltage, notes=f"confirmed tracer inference ({p.source}): {p.detail}", source="confirmed_inference")
        if recompute:
            self.w.recompute()

    def define_selected(self):
        for r in selected_rows(self.unm):
            net = cell(self.unm, r, 0)
            v, ok = QInputDialog.getDouble(self, "Define rail", f"Voltage of net '{net}' (V):", 0.0, -1000, 1000, 3)
            if ok:
                self.w.project.set_rail(net, v, notes="defined from the Unmapped panel")
        self.w.recompute()


class InputsTab(QWidget):
    HEAD = ["Category", "Target", "Parts", "Field", "Value (editable)", "Unit", "Status", "Required", "Reason / datasheet"]

    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        lay.addWidget(hint("This form is generated from THIS schematic: it lists only what the design needs. Required items that are unknown block the related checks (NOT-CHECKED) - "
                           "nothing is defaulted silently. Type values in the Value column, then Apply."))
        self.summary = QLabel(); lay.addWidget(self.summary)
        self.only = QCheckBox("Only items that need input or confirmation"); self.only.setChecked(True); self.only.toggled.connect(self.refresh)
        lay.addWidget(self.only)
        self.table = make_table(sortable=False)
        lay.addWidget(self.table, 1)
        b = QHBoxLayout()
        for text, fn, o in (("Apply entered values", self.apply, "primary"), ("Confirm inferred values (selected)", self.confirm_selected, ""),
                            ("Edit pin roles…", self.edit_pin_roles, ""), ("Add operating condition…", self.add_op, "")):
            bt = QPushButton(text)
            if o: bt.setObjectName(o)
            bt.clicked.connect(fn); b.addWidget(bt)
        b.addStretch(1); lay.addLayout(b)
        self.items = []

    def refresh(self):
        a = self.w.a
        form = a.form if a else None
        items = form.items if form else []
        if self.only.isChecked():
            items = [i for i in items if i.status != "ok"]
        self.items = items
        rows = [[i.category, i.target, ",".join(i.refdes), i.param, i.value, i.unit, i.status.upper(), "yes" if i.required else "no",
                 i.reason + (f"  [datasheet: {i.datasheet}]" if i.datasheet else "")] for i in items]
        set_table(self.table, self.HEAD, rows, colors=[ROW.get(i.status) for i in items], editable=[4], widths={8: 520})
        bl = len(form.blocking()) if form else 0
        self.summary.setText(f"<b>{bl}</b> required input(s) missing (these checks stay NOT-CHECKED)  |  {sum(1 for i in (form.items if form else []) if i.status == 'confirm')} inferred value(s) to confirm")

    def apply(self):
        n = 0
        for r, it in enumerate(self.items):
            txt = cell(self.table, r, 4).strip()
            if txt == "":
                continue
            try:
                v = float(txt)
            except ValueError:
                continue
            if it.status == "ok" and it.value == v:
                continue
            if it.store:
                apply_item(self.w.project, it, v); n += 1
        if n:
            self.w.recompute()

    def apply_value(self, item_id: str, value: float):
        it = next(i for i in self.w.a.form.items if i.id == item_id)
        apply_item(self.w.project, it, value)
        self.w.recompute()

    def confirm_selected(self):
        for r in selected_rows(self.table):
            it = self.items[r]
            if it.status == "confirm" and it.value is not None and it.store:
                apply_item(self.w.project, it, it.value)
        self.w.recompute()

    def edit_pin_roles(self):
        a = self.w.a
        if not a or not a.netlist: return
        ics = sorted(rd for rd, c in a.comps.items() if c.category in ("ic", "unknown") and rd in a.netlist.components)
        if not ics: return
        rd, ok = QInputDialog.getItem(self, "Pin roles", "Component:", ics, 0, False)
        if ok:
            PinRoleDialog(self, self.w, rd).exec()

    def add_op(self):
        rd, ok = QInputDialog.getText(self, "Operating condition", "RefDes:")
        if not ok or not rd.strip(): return
        for key, label in (("I_op", "Operating current (A) - blank to skip"), ("P_op", "Dissipation (W) - blank to skip"), ("Tj_op", "Junction temp (C) - blank to skip")):
            t, ok = QInputDialog.getText(self, "Operating condition", f"{rd}: {label}")
            if ok and t.strip():
                try: self.w.project.set_op(rd.strip(), key, float(t))
                except ValueError: pass
        self.w.recompute()


class PinRoleDialog(QDialog):
    def __init__(self, parent, win, rd: str):
        super().__init__(parent)
        self.w, self.rd = win, rd
        self.setWindowTitle(f"Pin roles for {rd}"); self.resize(560, 480)
        lay = QVBoxLayout(self)
        lay.addWidget(hint("Assign the function of each pin (used to find supply pins, regulator outputs, FB/SW pins). 'auto' keeps the pin-name based guess."))
        self.t = make_table(sortable=False)
        lay.addWidget(self.t)
        a = win.a
        pins = a.netlist.pins_of(rd)
        cur = win.project.data["pin_roles"].get(rd, {})
        set_table(self.t, ["Pin", "Pin name", "Net", "Auto role", "Override"], [[p.pin, p.pin_name, p.net, a.topo.role(rd, p.pin), ""] for p in pins])
        self.combos = []
        for i, p in enumerate(pins):
            cb = QComboBox(); cb.addItems(["auto"] + ROLES)
            if p.pin in cur: cb.setCurrentText(cur[p.pin])
            self.t.setCellWidget(i, 4, cb); self.combos.append((p.pin, cb))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel); bb.accepted.connect(self.accept); bb.rejected.connect(self.reject); lay.addWidget(bb)

    def accept(self):
        d = {pin: cb.currentText() for pin, cb in self.combos if cb.currentText() != "auto"}
        if d: self.w.project.data["pin_roles"][self.rd] = d
        else: self.w.project.data["pin_roles"].pop(self.rd, None)
        super().accept(); self.w.recompute()


class DeratingTab(QWidget):
    HEAD = ["Part", "MPN", "Check", "Net / rail", "Applied", "Rated", "Ratio", "Limit", "Allowable", "Margin %", "Status", "Std / class", "Factor", "Rating source", "Voltage basis", "EEE", "Reason / notes"]

    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.std = QComboBox(); self.cls = QComboBox()
        for s in list_standards():
            self.std.addItem(s["name"], s["id"])
        self.std.activated.connect(self.on_std); self.cls.activated.connect(self.on_cls)
        top.addWidget(QLabel("Standard:")); top.addWidget(self.std, 2); top.addWidget(QLabel("Class / level:")); top.addWidget(self.cls, 1)
        self.filter = QComboBox(); self.filter.addItems(["All", "FAIL", "WARN", "PASS", "NOT-CHECKED"]); self.filter.currentIndexChanged.connect(self.refresh)
        top.addWidget(QLabel("Show:")); top.addWidget(self.filter)
        lay.addLayout(top)
        self.note = QLabel(); self.note.setObjectName("hint"); self.note.setWordWrap(True); lay.addWidget(self.note)
        self.summary = QLabel(); lay.addWidget(self.summary)
        lay.addWidget(QLabel("<b>FAILURE table</b> (worst margin first)"))
        self.fail = make_table(sortable=False); self.fail.setMaximumHeight(190); lay.addWidget(self.fail)
        lay.addWidget(QLabel("<b>All results</b>"))
        self.table = make_table(); lay.addWidget(self.table, 1)
        b = QHBoxLayout()
        for text, fn in (("Export CSV…", lambda: self.export("csv")), ("Export HTML report…", lambda: self.export("html")), ("Export PDF report…", lambda: self.export("pdf"))):
            bt = QPushButton(text); bt.clicked.connect(fn); b.addWidget(bt)
        b.addStretch(1); lay.addLayout(b)

    def refresh(self):
        a = self.w.a
        if not a or not a.std:
            return
        self.std.blockSignals(True); self.cls.blockSignals(True)
        self.std.setCurrentIndex(max(0, self.std.findData(a.std.id)))
        self.cls.clear()
        for c in a.std.classes:
            self.cls.addItem(c["name"], c["id"])
        self.cls.setCurrentIndex(max(0, self.cls.findData(a.std.class_id)))
        self.std.blockSignals(False); self.cls.blockSignals(False)
        self.note.setText(("<b>" + a.std.document + "</b><br>" if a.std.document else "") + a.std.status_note + (" " + a.std.class_note if a.std.class_note else "")
                          + ("  Overrides active: " + str(len(a.std.overrides)) if a.std.overrides else ""))
        rows = a.derate_rows
        s = summarize(rows)
        self.summary.setText(f"<span style='color:#7fd99a'><b>PASS {s['PASS']}</b></span> &nbsp; <span style='color:#ffd966'><b>WARN {s['WARN']}</b></span> &nbsp; "
                             f"<span style='color:#ff8a8a'><b>FAIL {s['FAIL']}</b></span> &nbsp; <span style='color:#b0b6c0'><b>NOT-CHECKED {s['NOT-CHECKED']}</b></span> &nbsp;|&nbsp; "
                             f"unmapped nets: {len(a.unmapped)}")
        fl = failure_table(rows)
        mk = lambda r: [r.refdes, r.mpn, r.check, r.net, r.applied, r.rated, r.ratio, r.limit, r.allowable, None if r.margin is None else round(r.margin * 100, 1), r.status,
                        f"{r.standard}/{r.class_id}", (f"{r.factor_key} [{r.factor_state}] {r.factor_detail}".strip() if r.factor_key else ""), r.data_source, r.basis, r.eee_badge, r.reason + ("; " if r.notes else "") + "; ".join(r.notes)]
        set_table(self.fail, self.HEAD, [mk(r) for r in fl], colors=[ROW["FAIL"]] * len(fl), widths={16: 480})
        sel = self.filter.currentText()
        rr = [r for r in R.sorted_rows(rows) if sel in ("All", r.status)]
        set_table(self.table, self.HEAD, [mk(r) for r in rr], colors=[ROW.get(r.status) for r in rr], widths={16: 480})

    def on_std(self, _i=None):
        self.w.change_standard(self.std.currentData(), "")

    def on_cls(self, _i=None):
        self.w.change_standard(self.std.currentData(), self.cls.currentData())

    def export(self, kind: str):
        a = self.w.a
        p, _ = QFileDialog.getSaveFileName(self, "Export derating", "derating_report." + kind)
        if not p: return
        try:
            self.export_to(p, kind)
        except RuntimeError as e:
            QMessageBox.warning(self, "Export", str(e))

    def export_to(self, path: str, kind: str):
        a = self.w.a
        if kind == "csv": R.derate_csv(a, path)
        elif kind == "html": R.write(path, R.derate_html(a))
        else: html_to_pdf(R.derate_html(a), path)


class FactorsTab(QWidget):
    HEAD = ["Category", "Param", "Standard factor", "Active factor", "T1 (°C)", "T2 (°C)", "Tj cap (°C)", "Minus (°C)", "Overridden", "Source (document / table)", "VERIFY"]
    FIELDS = {3: "factor", 4: "t1", 5: "t2", 6: "tj_cap", 7: "minus"}

    def __init__(self, win):
        super().__init__()
        self.w = win
        lay = QVBoxLayout(self)
        self.title = QLabel(); lay.addWidget(self.title)
        self.warn = QLabel(); self.warn.setObjectName("banner"); self.warn.setWordWrap(True); lay.addWidget(self.warn)
        lay.addWidget(hint("Edit the 'Active factor' (and breakpoints) to OVERRIDE a factor. Overridden cells are marked and stored in the project file; reports list every override."))
        self.table = make_table(sortable=False); lay.addWidget(self.table, 1)
        self.table.itemChanged.connect(self.on_change)
        b = QHBoxLayout()
        bt = QPushButton("Reset selected to standard"); bt.clicked.connect(self.reset_selected); b.addWidget(bt)
        bt = QPushButton("Reset ALL overrides"); bt.clicked.connect(self.reset_all); b.addWidget(bt)
        b.addStretch(1); lay.addLayout(b)
        self.rows = []

    def refresh(self):
        a = self.w.a
        if not a or not a.std:
            return
        std = a.std
        self.title.setText(f"<b>{std.name}</b> - class/level: {std.class_name()} - file sha256 {std.file_hash[:16]}… - version {std.version}")
        self.warn.setVisible("cancelled" in std.status_note.lower() or "superseded" in std.status_note.lower())
        self.warn.setText(std.status_note)
        self.rows = std.all_rows()
        data, colors = [], []
        for e in self.rows:
            ov = e["overridden"]
            dv = e["default_values"]
            cv = e.get("curve", {})
            data.append([e["category_name"], e["label"], dv.get("factor"), e.get("factor"), cv.get("t1"), cv.get("t2"), e.get("tj_cap"), e.get("minus"),
                         ("OVERRIDDEN " + ", ".join(f"{k}={v:g}" for k, v in e["override_values"].items())) if ov else "",
                         e.get("source", ""), "[VERIFY]" if e.get("verify") or e.get("factor") is None else ""])
            colors.append("#5a4a14" if ov else ("#383c44" if e.get("factor") is None else None))
        set_table(self.table, self.HEAD, data, colors=colors, editable=[3, 4, 5, 6, 7], widths={9: 520})

    def on_change(self, item):
        r, c = item.row(), item.column()
        if c not in self.FIELDS or r >= len(self.rows):
            return
        e = self.rows[r]
        txt = item.text().strip()
        try:
            val = float(txt) if txt else None
        except ValueError:
            self.refresh(); return
        self.set_override(e["category"], e["key"], self.FIELDS[c], val)

    def set_override(self, cat: str, key: str, field: str, val: Optional[float]):
        std, _w = StandardSet.from_project_block(self.w.project.data["standard"]) if self.w.project.data.get("standard", {}).get("id") else (self.w.a.std, [])
        std.set_override(cat, key, field, val)
        self.w.project.data["standard"] = std.to_project_block()
        self.w.recompute()

    def reset_selected(self):
        std, _ = StandardSet.from_project_block(self.w.project.data["standard"])
        for r in selected_rows(self.table):
            e = self.rows[r]; std.reset(e["category"], e["key"])
        self.w.project.data["standard"] = std.to_project_block(); self.w.recompute()

    def reset_all(self):
        std, _ = StandardSet.from_project_block(self.w.project.data["standard"])
        std.reset()
        self.w.project.data["standard"] = std.to_project_block(); self.w.recompute()
