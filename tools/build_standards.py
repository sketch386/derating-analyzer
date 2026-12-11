"""One-shot converter: reuses the already-verified Flux Academy derating tables
(flux-academy-v3/src/assets/calc.js PARTS) and writes data-driven standards JSON files.
After generation the JSON files are the source of truth (edit them, not this script)."""
import json, os, re
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "fluxderate", "standards")
d = json.load(open(os.path.join(HERE, "_dump.json"), encoding="utf-8"))
PARTS = d["PARTS"]

CAT = {  # calc.js key -> (category id, display)
 "res_film": ("resistor_film", "Resistor - film / chip"),
 "res_ww": ("resistor_wirewound", "Resistor - wirewound power"),
 "cap_cer": ("capacitor_ceramic", "Capacitor - ceramic (MLCC)"),
 "cap_ta": ("capacitor_tantalum", "Capacitor - solid tantalum"),
 "cap_al": ("capacitor_aluminum", "Capacitor - aluminum electrolytic"),
 "cap_film": ("capacitor_film", "Capacitor - plastic film"),
 "diode": ("diode", "Diode / rectifier / Schottky"),
 "fet": ("transistor", "Transistor - MOSFET / BJT"),
 "ic_lin": ("ic_linear", "IC - linear / analog"),
 "ic_dig": ("ic_digital", "IC - digital"),
 "conn": ("connector", "Connector"),
 "relay": ("relay", "Relay / switch contacts"),
 "mag": ("magnetics", "Magnetics (inductor / transformer / ferrite)"),
 "wire": ("wire", "Wire / cable (by AWG)"),
}

def param_of(label):
    l = label.lower()
    if l.startswith("power"): return "power"
    if "vgs" in l: return "vgs"
    if "vs dwv" in l: return "voltage_dwv"
    if "reverse voltage" in l: return "reverse_voltage"
    if "surge voltage" in l or "transient voltage" in l or "supply voltage (surge)" in l: return "surge_voltage"
    if "input signal voltage" in l: return "input_voltage"
    if l.startswith("voltage") or "piv" in l or "inverse voltage" in l or "breakdown" in l or "vds" in l or "supply voltage" in l: return "voltage"
    if "surge" in l and "current" in l: return "surge_current"
    if "ripple" in l: return "ripple_current"
    if "current" in l: return "current"
    if "junction" in l: return "tj"
    if "hot-spot" in l: return "hotspot"
    return "other"

def rows_for(std, key, rows):
    out, seen = [], {}
    for r in rows:
        p = param_of(r["p"])
        k = p
        seen[p] = seen.get(p, 0) + 1
        if seen[p] > 1: k = f"{p}_{seen[p]}"
        e = {"key": k, "param": p, "label": r["p"], "unit": r.get("u", ""),
             "factor": r.get("f"), "source": r.get("src", ""), "verify": r.get("f") is None}
        if r.get("curve"): e["curve"] = r["curve"]
        tj = r.get("tj")
        if tj is not None and tj is not True: e["tj_cap"] = tj
        if r.get("minus") is not None: e["minus"] = r["minus"]
        out.append(e)
    return out

def build(std_key, sid, name, doc, version, note, default_class=None, classes=None):
    cats = {}
    for ck, (cid, cname) in CAT.items():
        rows = PARTS[ck]["rows"].get(std_key, [])
        if not rows: continue
        if ck == "relay" and std_key == "eee":
            # split switch vs relay (two different EEE-INST-002 tables)
            sw, rl = rows[0], rows[1]
            cats["switch"] = {"name": "Switch contacts", "note": "", "factors": rows_for(std_key, "switch", [sw])}
            cats["relay"] = {"name": "Relay contacts", "note": "", "factors": rows_for(std_key, "relay", [rl])}
            continue
        c = {"name": cname, "note": PARTS[ck].get("note", ""), "factors": rows_for(std_key, ck, rows)}
        cats[cid] = c
    return {"id": sid, "name": name, "document": doc, "version": version, "status_note": note,
            "classes": classes or [{"id": "default", "name": "Default"}], "default_class": default_class or "default",
            "class_note": "", "categories": cats}

def post_eee(s):
    c = s["categories"]
    # tantalum: temperature-dependent rows
    f = c["capacitor_tantalum"]["factors"]
    f[0]["key"] = "voltage_le70"; f[0]["ta_range"] = [-273, 70]
    f[1]["key"] = "voltage_110"; f[1]["ta_range"] = [110, 1000]
    f[1]["note"] = "Between 70 and 110 C the engine uses the more conservative 0.30 and tags [VERIFY] (interpolation not sourced)."
    # connector: add rated-working-voltage form of the same table note
    cf = c["connector"]["factors"]
    cf.insert(0, {"key": "voltage", "param": "voltage", "label": "Operating voltage (vs rated working voltage)", "unit": "V",
                  "factor": 0.75, "source": "EEE-INST-002 Sec. C3 Table 5: 25% of DWV, or 75% of rated working voltage, whichever is lower",
                  "verify": False})
    # magnetics: operating voltage vs DWV stays voltage_dwv; hotspot rule has f=1, minus=20
    s["class_note"] = ("EEE-INST-002 derating tables are applied here as a single factor set for all part Levels. "
        "Level-specific differences (if any) are NOT populated - [VERIFY] against your copy and use overrides / by_class entries.")
    return s

eee = build("eee", "eee-inst-002", "NASA EEE-INST-002 (primary, default)",
    "NASA/TP-2003-212242 EEE-INST-002, Instructions for EEE Parts Selection, Screening, Qualification, and Derating (GSFC, 5/03 w/ Addendum 1)",
    "2003-05 + Add.1 (factors reused from Flux Academy v3 derating tool)",
    "Factors pre-populated from the verified Flux Academy derating tool tables; each row cites section/table. Rows with factor=null are not sourced - [VERIFY]. Hybrid / relay / switch / wire tables beyond those listed are not included.",
    "level1", [{"id": "level1", "name": "Level 1 (Class 1 flight - most stringent)"},
               {"id": "level2", "name": "Level 2"}, {"id": "level3", "name": "Level 3"}])
eee = post_eee(eee)

nav = build("nav", "navsea-te000", "NAVSEA TE000-AB-GTP-010",
    "NAVSEA TE000-AB-GTP-010 Rev 1 Chg A (28 Feb 1991), Chapter I", "Rev 1 Chg A (1991)",
    "Reused from Flux Academy v3 derating tool; rows with factor=null say 'see Ch. II curves' and are [VERIFY] - enter from your copy.")
com = build("rot", "commercial", "Commercial rule of thumb",
    "Common commercial practice (rule of thumb, not a standard)", "1",
    "Not a standard. Quick sanity preset only. Per-row factors are generic rules of thumb - [VERIFY] for your product.")
# MIL-STD-975: structure only, no sourced numbers
m975_cats = {}
for cid, c in eee["categories"].items():
    m975_cats[cid] = {"name": c["name"], "note": "", "factors": [
        {"key": f["key"], "param": f["param"], "label": f["label"], "unit": f["unit"], "factor": None,
         "source": "MIL-STD-975 derating guidelines (Appendix A style) - value not sourced, enter from your copy", "verify": True}
        for f in c["factors"]]}
m975 = {"id": "mil-std-975", "name": "MIL-STD-975 derating guidelines (cancelled - secondary)",
    "document": "MIL-STD-975M (NASA Standard EEE Parts List) Appendix A derating guidelines",
    "version": "structure-only", 
    "status_note": "MIL-STD-975 was cancelled/superseded (NASA moved to EEE-INST-002 and program-specific parts lists). No factors are shipped because they could not be sourced offline: every factor is null and [VERIFY]. Type the values from your copy using the Factors panel (stored as project overrides) or edit this JSON.",
    "classes": [{"id": "default", "name": "Default"}], "default_class": "default", "class_note": "", "categories": m975_cats}

for fn, s in [("eee-inst-002", eee), ("mil-std-975", m975), ("navsea-te000", nav), ("commercial", com)]:
    json.dump(s, open(os.path.join(OUT, fn + ".json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(fn, len(s["categories"]), "categories")
# wire table for reference
json.dump({"source": "EEE-INST-002 Sec. W1 Table 4A (200 C wire, <=70 C ambient, vacuum; x0.8 for 150 C wire, x0.7 for 135 C)",
           "awg": {k: {"bundle_a": v[0], "single_a": v[1]} for k, v in d["WIRE"].items()},
           "verify": "[VERIFY] column meaning (bundle vs single) copied from calc.js order [first,second]"},
          open(os.path.join(OUT, "eee-inst-002-wire.json"), "w"), indent=1)
