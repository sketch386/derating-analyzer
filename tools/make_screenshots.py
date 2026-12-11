"""Dev-only: renders every tab of the GUI offscreen into docs/shots/ using the sample project."""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["FLUXDERATE_SETTINGS"] = os.path.join(tempfile.gettempdir(), "fluxderate_shots_settings.json")
from PySide6.QtWidgets import QApplication
from fluxderate.gui.common import apply_theme
from fluxderate.gui.main_window import MainWindow
from fluxderate.partsdb.db import PartsDB
from fluxderate.project import Project

OUT = os.path.join(ROOT, "docs", "shots")
os.makedirs(OUT, exist_ok=True)
app = QApplication([]); apply_theme(app)
S = os.path.join(ROOT, "sample_project")
settings = {"datasheet_root": os.path.join(S, "datasheets"), "parts_db_path": ":memory:", "apl_path": os.path.join(S, "apl_example"), "reviewer_name": "L. Rodriguez"}
w = MainWindow(Project.load(os.path.join(S, "sample.derate.json")), settings, PartsDB(":memory:"))
w.setFixedSize(1500, 900); w.show(); app.processEvents()
# show a factor override so the marker is visible in the Derating / Factors shots
w.t_factors.set_override("resistor_film", "power", "factor", 0.5)
names = ["01_project_import", "02_rails_unmapped", "03_inputs_form", "04_derating", "05_factors", "06_fmea", "07_eee_parts", "08_datasheets", "09_settings"]
for i, n in enumerate(names):
    w.tabs.setCurrentIndex(i); app.processEvents()
    w.grab().save(os.path.join(OUT, n + ".png"))
# inputs tab with the full list
w.tabs.setCurrentIndex(2); w.t_inputs.only.setChecked(False); app.processEvents(); w.grab().save(os.path.join(OUT, "03b_inputs_form_all.png"))
print("saved", len(os.listdir(OUT)), "screenshots to", OUT)
