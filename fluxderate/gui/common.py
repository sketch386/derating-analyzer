"""Shared GUI helpers: dark theme, table helpers, drag-and-drop zone. PySide6 only (Fusion style, no exotic widgets)."""
from __future__ import annotations
from typing import Callable, Dict, List, Optional, Sequence
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QHeaderView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout)

BG, PANEL, TEXT, ACCENT = "#14171c", "#1c2128", "#e6e9ef", "#4da3ff"
ROW = {"FAIL": "#5c1f24", "WARN": "#5a4a14", "PASS": "#1b4129", "NOT-CHECKED": "#383c44", "red": "#5c1f24", "yellow": "#5a4a14", "green": "#1b4129",
       "NON-COMPLIANT": "#5c1f24", "COMPLIANT": "#1b4129", "WAIVED": "#1f3d63", "needed": "#5c1f24", "confirm": "#5a4a14", "ok": None, "NEW": "#1f3d63"}

QSS = f"""
* {{ font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', Arial, sans-serif; font-size: 10pt; color: {TEXT}; }}
QMainWindow, QDialog, QWidget {{ background: {BG}; }}
QTabWidget::pane {{ border: 1px solid #2c333d; border-radius: 6px; top: -1px; }}
QTabBar::tab {{ background: {PANEL}; padding: 8px 16px; border: 1px solid #2c333d; border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: #263040; color: white; border-color: {ACCENT}; }}
QGroupBox {{ border: 1px solid #2c333d; border-radius: 8px; margin-top: 14px; padding: 10px 6px 6px 6px; background: {PANEL}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {ACCENT}; font-weight: 600; }}
QPushButton {{ background: #2a3342; border: 1px solid #3a4658; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ background: #34415a; border-color: {ACCENT}; }}
QPushButton:pressed {{ background: #1f2a3d; }}
QPushButton#primary {{ background: #1e5fae; border-color: #3b86e0; font-weight: 600; }}
QPushButton#primary:hover {{ background: #2873cc; }}
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QTextEdit, QPlainTextEdit {{ background: #10141a; border: 1px solid #343d4b; border-radius: 5px; padding: 4px 6px; selection-background-color: #2f6fb5; }}
QComboBox QAbstractItemView {{ background: #10141a; selection-background-color: #2f6fb5; }}
QTableWidget {{ background: #10141a; gridline-color: #2a313c; border: 1px solid #2c333d; border-radius: 6px; alternate-background-color: #151a21; selection-background-color: #2f6fb5; selection-color: white; }}
QHeaderView::section {{ background: #222a36; padding: 5px; border: none; border-right: 1px solid #333c4a; border-bottom: 1px solid #333c4a; font-weight: 600; }}
QProgressBar {{ border: 1px solid #343d4b; border-radius: 6px; background: #10141a; text-align: center; height: 18px; }}
QProgressBar::chunk {{ background: #2e9b5e; border-radius: 5px; }}
QStatusBar {{ background: {PANEL}; border-top: 1px solid #2c333d; }}
QLabel#banner {{ background: #4a3a12; color: #ffe29a; border: 1px solid #a8872a; border-radius: 6px; padding: 6px 10px; font-weight: 600; }}
QLabel#example {{ background: #5c1f24; color: #ffd0d0; border: 1px solid #b84a52; border-radius: 6px; padding: 6px 10px; font-weight: 600; }}
QLabel#hint {{ color: #9aa5b5; }}
QFrame#drop {{ border: 2px dashed #4a5a73; border-radius: 12px; background: #171d26; }}
QFrame#drop[hover="true"] {{ border-color: {ACCENT}; background: #1b2635; }}
QSplitter::handle {{ background: #2a313c; }}
QScrollBar:vertical {{ background: {BG}; width: 12px; }} QScrollBar::handle:vertical {{ background: #3a4658; border-radius: 5px; min-height: 24px; }}
QScrollBar:horizontal {{ background: {BG}; height: 12px; }} QScrollBar::handle:horizontal {{ background: #3a4658; border-radius: 5px; min-width: 24px; }}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(BG)); pal.setColor(QPalette.WindowText, QColor(TEXT)); pal.setColor(QPalette.Base, QColor("#10141a"))
    pal.setColor(QPalette.AlternateBase, QColor("#151a21")); pal.setColor(QPalette.Text, QColor(TEXT)); pal.setColor(QPalette.Button, QColor("#2a3342"))
    pal.setColor(QPalette.ButtonText, QColor(TEXT)); pal.setColor(QPalette.Highlight, QColor("#2f6fb5")); pal.setColor(QPalette.HighlightedText, QColor("white"))
    app.setPalette(pal)
    app.setStyleSheet(QSS)


def make_table(sortable: bool = True, stretch_last: bool = False) -> QTableWidget:
    t = QTableWidget()
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.ExtendedSelection)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(26)
    t.horizontalHeader().setStretchLastSection(stretch_last)
    t.setSortingEnabled(False)
    t._sortable = sortable
    return t


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.5g}"
    return str(v)


def set_table(t: QTableWidget, headers: Sequence[str], rows: Sequence[Sequence], colors: Optional[Sequence[Optional[str]]] = None,
              editable: Sequence[int] = (), widths: Optional[Dict[int, int]] = None, tooltips: Optional[Sequence[str]] = None) -> None:
    t.blockSignals(True)
    t.setSortingEnabled(False)
    t.clear()
    t.setColumnCount(len(headers))
    t.setHorizontalHeaderLabels(list(headers))
    t.setRowCount(len(rows))
    for i, r in enumerate(rows):
        col = colors[i] if colors else None
        for j, v in enumerate(r):
            it = QTableWidgetItem()
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                it.setData(Qt.DisplayRole, float(v) if isinstance(v, float) else v)
                if isinstance(v, float):
                    it.setText(_s(v))
            else:
                it.setText(_s(v))
            fl = it.flags() | Qt.ItemIsSelectable | Qt.ItemIsEnabled
            fl = (fl | Qt.ItemIsEditable) if j in editable else (fl & ~Qt.ItemIsEditable)
            it.setFlags(fl)
            if col:
                it.setBackground(QBrush(QColor(col)))
            if tooltips and tooltips[i]:
                it.setToolTip(tooltips[i])
            t.setItem(i, j, it)
    t.resizeColumnsToContents()
    for j in range(len(headers)):
        if t.columnWidth(j) > 360:
            t.setColumnWidth(j, 360)
    if widths:
        for j, w in widths.items():
            t.setColumnWidth(j, w)
    if getattr(t, "_sortable", False):
        t.setSortingEnabled(True)
    t.blockSignals(False)


def cell(t: QTableWidget, r: int, c: int) -> str:
    it = t.item(r, c)
    return it.text() if it else ""


def selected_rows(t: QTableWidget) -> List[int]:
    return sorted({i.row() for i in t.selectedIndexes()})


class DropZone(QFrame):
    """Drag-and-drop import zone: emits the dropped local file paths."""
    files_dropped = Signal(list)

    def __init__(self, text: str = "Drop netlist (.NET / .csv), BOM (.csv / .xlsx), rails (.yaml / .csv) or a project (.json) here"):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.setMinimumHeight(96)
        lay = QVBoxLayout(self)
        self.label = QLabel(text)
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setWordWrap(True)
        f = QFont(); f.setPointSize(11); self.label.setFont(f)
        lay.addWidget(self.label)

    def _hover(self, on: bool):
        self.setProperty("hover", on)
        self.style().unpolish(self); self.style().polish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction(); self._hover(True)

    def dragLeaveEvent(self, e):
        self._hover(False)

    def dropEvent(self, e):
        self._hover(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            e.acceptProposedAction()


def hint(text: str) -> QLabel:
    l = QLabel(text); l.setObjectName("hint"); l.setWordWrap(True)
    return l
