"""Pin-name -> function role classification, and power-pin detection."""
from __future__ import annotations
import re
from typing import Dict, List, Optional

ROLES = ["supply_pos", "supply_neg", "gnd", "sw", "fb", "en", "pgood", "boot", "vref", "in_p", "in_n", "out", "vout", "ainput", "other"]

# order matters (first match wins). Applied to each '/'-separated alternative of the pin name.
_RULES = [
    ("gnd", r"^(?:[ADPCS]?GND\w*|GROUND|PGND|EP|EPAD|PAD|AVSS|DVSS|VSS\w*|RTN|COM)$"),
    ("sw", r"^(?:SW\d*|LX\d*|PH\d*|SWITCH|SWN|SWP|LSW|HSW)$"),
    ("boot", r"^(?:BOOT\d*|BST\d*|BS|CBOOT|BTST)$"),
    ("fb", r"^(?:FB\d*|VFB|VSENSE|ADJ\w*|SENSE|FBK)$"),
    ("en", r"^(?:EN\d*|ENABLE|ON|ON/?OFF|SHDN|SD|RUN|ENA|ENB|nEN|EN_?N|CE)$"),
    ("pgood", r"^(?:PGOOD|PG|PWRGD|POK|PGD|PWRGOOD|RESET|nRESET|RST)$"),
    ("vref", r"^(?:VREF\w*|REF\w*|REFP|REFIN|REF\+|VREFP|AVREF)$"),
    ("in_p", r"^(?:IN\+|INP|\+IN|NI|IN_?P|\+|INA\+|\+INA)$"),
    ("in_n", r"^(?:IN-|INN|-IN|IN_?N|-|INA-|-INA)$"),
    ("ainput", r"^(?:AIN\d*|AN\d+|ADC\w*|IN\d+|CH\d+|SIG\w*|SENSE_?IN)$"),
    ("supply_neg", r"^(?:V-|VEE|VNEG|-V|VS-|V_?NEG|VMINUS|-VS|VEE\d*)$"),
    ("vout", r"^(?:VOUT\d*|VO|VREG|OUTPUT|OUT_REG)$"),
    ("supply_pos", r"^(?:VIN\d*|VI|VCC\w*|VDD\w*|VS\+?|V\+|\+V|\+VS|VPOS|VBUS|VBAT|VSUP|AVDD\w*|DVDD\w*|AVCC|DVCC|PVIN\w*|PVDD\w*|VCCA|VCCB|VCCIO\w*|VBATT|V_?IN|VPWR|IN|VP|VM|VDDIO\w*)$"),
    ("out", r"^(?:OUT\d*|OUTPUT|OUTA|OUTB|VOUTA|VO\d)$"),
]
_RULES_C = [(r, re.compile(p, re.I)) for r, p in _RULES]


def classify_pin_name(name: str, kind: str = "") -> str:
    """kind: part function (ldo/buck/opamp/...). 'OUT' means regulator output on regulators, signal output on op-amps."""
    if not name:
        return "other"
    for alt in re.split(r"[/|,]", name.strip()):
        alt = alt.strip()
        for role, rx in _RULES_C:
            if rx.match(alt):
                if role == "out" and kind in ("ldo", "buck", "boost", "load_switch", "ref"):
                    return "vout"
                if role == "supply_pos" and alt.upper() == "IN" and kind not in ("ldo", "load_switch", "buck", "boost", "ref"):
                    return "ainput"
                if role == "supply_pos" and alt.upper() == "IN" and kind == "ref":
                    return "supply_pos"
                if role == "gnd" and alt.upper() == "VSS" and kind in ("opamp",):
                    return "supply_neg"
                if role == "fb" and alt.upper() == "VS" and kind == "opamp":
                    return "supply_pos"
                return role
    return "other"


def is_power_role(role: str) -> bool:
    return role in ("supply_pos", "supply_neg", "vout")
