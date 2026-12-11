"""HTML -> PDF using Qt's QTextDocument (PySide6). If PySide6 is not installed, raise a clear message and keep the HTML output."""
from __future__ import annotations
import os, sys

_APP = None


def html_to_pdf(html: str, path: str, landscape: bool = True) -> str:
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextDocument
        from PySide6.QtCore import QMarginsF
    except ImportError:
        raise RuntimeError("PDF export needs PySide6 (pip install PySide6). The HTML report was still written - open it and Print to PDF.")
    global _APP
    if QApplication.instance() is None:
        if sys.platform not in ("win32", "darwin") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")       # headless Linux / CI
        _APP = QApplication([])
    w = QPdfWriter(path)
    w.setPageSize(QPageSize(QPageSize.Letter))
    w.setPageOrientation(QPageLayout.Landscape if landscape else QPageLayout.Portrait)
    w.setPageMargins(QMarginsF(10, 10, 10, 10))
    doc = QTextDocument()
    doc.setHtml(html)
    doc.print_(w)
    return path
