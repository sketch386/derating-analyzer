"""Canonical parameter names, units and which part categories need which absolute-max ratings."""
PARAMS = {
    "V_rated": ("V", "Rated (working) voltage"),
    "P_rated": ("W", "Rated power (at 25 C / spec temp)"),
    "I_rated": ("A", "Rated current"),
    "Vds_max": ("V", "Drain-source voltage max"),
    "Vgs_max": ("V", "Gate-source voltage max"),
    "Id_max": ("A", "Continuous drain current max"),
    "Pd_max": ("W", "Power dissipation max"),
    "Vce_max": ("V", "Collector-emitter voltage max"),
    "Ic_max": ("A", "Collector current max"),
    "Vcc_max": ("V", "Supply voltage abs max"),
    "Vin_abs": ("V", "Input / signal pin voltage abs max"),
    "Vr_max": ("V", "Reverse / PIV voltage max"),
    "If_max": ("A", "Forward current max"),
    "Tj_max": ("C", "Max junction temperature"),
    "Vref": ("V", "Feedback reference voltage (for Vout estimate)"),
    "Vcm_min": ("V", "Input common-mode range min (relative to ground)"),
    "Vcm_max": ("V", "Input common-mode range max (relative to ground)"),
}
# parameters the datasheet extractor tries to find
EXTRACTABLE = ["Vds_max", "Vgs_max", "Id_max", "Pd_max", "Vce_max", "Ic_max", "Vcc_max", "Vin_abs", "Vr_max", "If_max", "Tj_max"]

SOURCES = ("manual_entry", "parsed_datasheet", "seed_generic")
VERIFY_TAGS = {
    "parsed_datasheet": "[VERIFY - parsed from datasheet]",
    "seed_generic": "[VERIFY - from datasheet]",
    "manual_entry": "",
}

# which ratings each category needs (param, engine check it feeds)
REQUIRED_BY_CATEGORY = {
    "resistor": ["P_rated", "V_rated"],
    "capacitor": ["V_rated"],
    "ferrite": [],
    "inductor": [],
    "diode": ["Vr_max"],
    "led": [],
    "transistor": ["Vds_max", "Vgs_max"],
    "ic": ["Vcc_max"],
    "connector": ["V_rated"],
    "relay": [],
    "fuse": [],
}
