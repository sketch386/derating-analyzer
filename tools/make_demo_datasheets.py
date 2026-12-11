"""Dev-only: writes tiny FICTIONAL demo datasheets (needs reportlab; the app itself does not). Output: sample_project/datasheets/"""
import os
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT = os.path.join(os.path.dirname(__file__), "..", "sample_project", "datasheets")
DEMOS = {
    "TPS54331": [("Input voltage VIN", "VIN", "-0.3", "30", "V"), ("Supply Voltage VCC", "VCC", "-0.3", "28", "V"), ("Output current IOUT", "IOUT", "", "3.5", "A"),
                 ("Operating junction temperature TJ", "TJ", "-40", "150", "C"), ("Total power dissipation PD", "PD", "", "1.5", "W")],
    "ADS8866": [("Analog supply voltage AVDD", "VCC", "-0.3", "6", "V"), ("Analog input voltage AINP", "VIN", "-0.3", "6.3", "V"), ("Operating junction temperature TJ", "TJ", "-40", "150", "C")],
    "BSS138": [("Drain-source voltage VDS", "VDS", "", "50", "V"), ("Gate-source voltage VGS", "VGS", "-20", "20", "V"), ("Continuous drain current ID", "ID", "", "0.22", "A"),
               ("Total power dissipation PD", "PD", "", "0.36", "W"), ("Operating junction temperature TJ", "TJ", "-55", "150", "C")],
}
os.makedirs(OUT, exist_ok=True)
for name, rows in DEMOS.items():
    c = canvas.Canvas(os.path.join(OUT, name + ".pdf"), pagesize=letter)
    y = 740
    for line in ("EXAMPLE DATASHEET - FICTIONAL NUMBERS -", f"NOT THE REAL {name} DATASHEET", "1 Features", "Demo file used by the sample project to show datasheet parsing."):
        c.drawString(72, y, line); y -= 18
    y -= 10; c.drawString(72, y, "6.1 Absolute Maximum Ratings"); y -= 24
    c.drawString(72, y, "Parameter"); c.drawString(300, y, "Symbol"); c.drawString(360, y, "Min"); c.drawString(410, y, "Max"); c.drawString(460, y, "Unit"); y -= 16
    for p, s, lo, hi, u in rows:
        c.drawString(72, y, p); c.drawString(300, y, s); c.drawString(360, y, lo); c.drawString(410, y, hi); c.drawString(460, y, u); y -= 16
    c.save()
print("ok")
