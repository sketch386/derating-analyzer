"""Regenerates sample_project/sample.derate.json (demo numbers only - all part ratings below are EXAMPLE values)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from fluxderate.project import Project
from fluxderate.rails.railmap import RailMap, Rail
from fluxderate.partsdb.mpn_match import normalize_mpn as n
from fluxderate.engine.standards import StandardSet
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sample_project")
p = Project()
p.data["name"] = "Sample: 12V bus -> buck -> 3V3 -> ADC (1V5 Vref) with +/-5V op-amp"
p.data["files"].update({"netlist": os.path.join(D, "sample_netlist.csv"), "bom": os.path.join(D, "sample_bom.csv"), "rails": os.path.join(D, "rails.yaml")})
rm = RailMap.load(os.path.join(D, "rails.yaml"))
# the engineer confirmed the tracer's proposals for these two regulator-output nets (VAUX is deliberately left unmapped)
rm.add(Rail("3V3", 3.328, "3V3", notes="confirmed tracer inference: Vout = Vref*(1+R1/R2) = 0.8*(1+31.6k/10k)", source="confirmed_inference"))
rm.add(Rail("1V5", 1.5, "1V5", notes="confirmed tracer inference (net-name hint 1V5 on REF3015 output)", source="confirmed_inference"))
p.set_rail_map(rm)
demo = "EXAMPLE demo value - [VERIFY - from datasheet]"
pp = p.data["part_params"]
pp[n("TPS54331DR")] = {"Vref": {"value": 0.8, "unit": "V", "note": "EXAMPLE demo value - [VERIFY - from datasheet]"}}
pp[n("ADS8866")] = {"Vcc_max": {"value": 6.0, "unit": "V", "note": demo}, "Vin_abs": {"value": 6.0, "unit": "V", "note": demo}}
pp[n("OPA277UA")] = {"Vcc_max": {"value": 36.0, "unit": "V", "note": demo}, "Vin_abs": {"value": 36.0, "unit": "V", "note": demo}}
pp[n("BSS138")] = {"Vds_max": {"value": 50.0, "unit": "V", "note": demo}}          # Vgs_max deliberately missing
pp[n("SN74LVC1G17DBVR")] = {"Vin_abs": {"value": 6.5, "unit": "V", "note": demo}}  # Vcc_max not needed: its supply net VAUX is unmapped
p.data["op_conditions"] = {}
p.data["eee"]["rad_profile"] = {"label": "EXAMPLE mission (user-entered numbers)", "tid_req_krad": 20.0, "rdm": 2.0, "sel_let_min": 37.0, "seu_required": False, "eldrs_reject": True}
p.data["fmea"]["safety_critical"] = {"nets": ["3V3"], "parts": []}
p.data["standard"] = StandardSet.load("eee-inst-002").to_project_block()
out = os.path.join(D, "sample.derate.json")
p.save(out)
print("wrote", out)
