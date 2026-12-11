"""Pipeline: project -> parse -> rails -> topology -> unmapped -> derating -> datasheets -> form -> EEE -> FMEA.
Everything here is GUI-free so the CLI and the tests exercise the same code the GUI shows."""
from __future__ import annotations
import os
from typing import Dict, List, Optional
from . import __version__
from .engine.derating_engine import DerateContext, DerateRow, DerateSettings, DeratingEngine, summarize as derate_summary
from .engine.fmea_engine import FmeaGenerator, FmeaResult
from .engine.standards import StandardSet, DEFAULT_STANDARD
from .engine.triple_e_engine import Requirements, TripleEEngine, EeeLine, summarize as eee_summary, refdes_status
from .formgen.forms import Form, generate_form
from .model import BomLine, Component, Netlist
from .parser.bom_parser import merge_components, parse_bom
from .parser.netlist_parser import parse_netlist, parse_pin_names_csv, read_text
from .partsdb.apl import ImportReport, import_path, apl_sources
from .partsdb.datasheets import CoverageRow, DatasheetIndex, coverage, ensure_parsed
from .partsdb.db import PartsDB
from .partsdb.resolver import ParamResolver
from .project import Project, sha256_file
from .rails.railmap import Rail, RailMap
from .rails.suggester import suggest_rails
from .settings import load_settings
from .tracer.topology import Topology, load_families
from .tracer.unmapped import UnmappedNet, find_unmapped


class Analysis:
    def __init__(self, project: Project, settings: Optional[dict] = None, db: Optional[PartsDB] = None, accept_inferred: bool = False,
                 parse_datasheets: bool = True, apl_import: bool = True):
        self.p = project
        self.settings = settings or load_settings()
        self.db = db or PartsDB(self.settings["parts_db_path"])
        self.accept_inferred = accept_inferred
        self.parse_datasheets = parse_datasheets
        self.apl_import = apl_import
        self.warnings: List[str] = []
        self.netlist: Optional[Netlist] = None
        self.bom: List[BomLine] = []
        self.comps: Dict[str, Component] = {}
        self.rails = RailMap()
        self.topo: Optional[Topology] = None
        self.topo_prov: Optional[Topology] = None
        self.unmapped: List[UnmappedNet] = []
        self.std: Optional[StandardSet] = None
        self.derate_rows: List[DerateRow] = []
        self.coverage: List[CoverageRow] = []
        self.form: Form = Form()
        self.eee_lines: List[EeeLine] = []
        self.eee_import_reports: List[ImportReport] = []
        self.requirements: Optional[Requirements] = None
        self.fmea: Optional[FmeaResult] = None
        self.fmea_gen: Optional[FmeaGenerator] = None
        self.inferred_accepted: List[str] = []
        self.ds_index: Optional[DatasheetIndex] = None
        self.resolver: Optional[ParamResolver] = None

    # ------------------------------------------------------------------
    def load_inputs(self) -> None:
        f = self.p.files
        self.netlist = None
        if f.get("netlist") and os.path.isfile(f["netlist"]):
            self.netlist = parse_netlist(f["netlist"])
            if f.get("pin_names") and os.path.isfile(f["pin_names"]):
                self.netlist.merge_pin_names(parse_pin_names_csv(read_text(f["pin_names"])))
            if not any(pr.pin_name for prs in self.netlist.nets.values() for pr in prs):
                self.warnings.append("The netlist carries no pin names: power pins cannot be auto-detected. Import a RefDes,Pin,PinName CSV or assign Pin roles.")
        elif f.get("netlist"):
            self.warnings.append(f"Netlist file not found: {f['netlist']}")
        self.bom = []
        if f.get("bom") and os.path.isfile(f["bom"]):
            self.bom, _cols, w = parse_bom(f["bom"], self.p.data.get("bom_mapping") or None)
            self.warnings += w
        elif f.get("bom"):
            self.warnings.append(f"BOM file not found: {f['bom']}")
        self.comps = merge_components(self.netlist, self.bom)
        rm = self.p.rail_map()
        if not rm.rails and f.get("rails") and os.path.isfile(f["rails"]):
            rm = RailMap.load(f["rails"])
        self.rails = rm

    def _topology(self, rails: RailMap, provisional: bool) -> Topology:
        return Topology(self.netlist, self.comps, rails, families=load_families(self.p.data.get("part_families")),
                        pin_roles=self.p.data.get("pin_roles"), param_lookup=self.resolver.lookup_fn(self.comps),
                        net_bounds=self.p.data.get("net_bounds"), include_provisional=provisional)

    def run(self) -> "Analysis":
        self.warnings = []
        self.load_inputs()
        self.resolver = ParamResolver(self.db, self.p.data["part_params"])
        # datasheets first: parsed values (still unconfirmed) feed coverage / form
        self.ds_index = DatasheetIndex(self.settings.get("datasheet_root", ""))
        mpn_refs: Dict[str, List[str]] = {}
        for bl in self.bom:
            if bl.mpn:
                mpn_refs.setdefault(bl.mpn, []).extend(bl.refdes)
        if self.parse_datasheets:
            for mpn in mpn_refs:
                ms = self.ds_index.find(mpn)
                if ms:
                    conf = self.p.data["datasheet_confirmed"].get(mpn)
                    best = ms[0]
                    if not best.needs_confirmation or conf in [m.payload for m in ms]:
                        try:
                            ensure_parsed(self.db, mpn, conf or best.payload)
                        except OSError as e:
                            self.warnings.append(f"datasheet read error for {mpn}: {e}")
        self.coverage = coverage(self.ds_index, mpn_refs, self.p.data["datasheet_confirmed"], self.db)
        if self.netlist is not None:
            rails = self.rails
            self.topo = self._topology(rails, False)
            self.inferred_accepted = []
            if self.accept_inferred:
                for _ in range(4):
                    new = {n: pr for n, pr in self.topo.proposals.items() if pr.voltage is not None and rails.voltage_of(n) is None}
                    if not new:
                        break
                    rails = RailMap(list(rails.rails))
                    for n, pr in new.items():
                        rails.add(Rail(net=n, voltage=pr.voltage, domain=n, notes=f"auto-accepted inference ({pr.source}): {pr.detail}", source="auto_accepted_inference"))
                        self.inferred_accepted.append(n)
                    self.topo = self._topology(rails, False)
                self.rails = rails
            self.topo_prov = self._topology(self.rails, True)
            self.unmapped = find_unmapped(self.topo, self.rails, self.p.data.get("power_pins"))
            self.std = self._load_std()
            ctx = DerateContext(self.comps, self.topo, self.resolver, self.std,
                                DerateSettings(self.p.data["ambient_c"], self.p.data["warn_fraction"], self.p.data["temp_margin_c"]),
                                self.p.data["op_conditions"], [u.net for u in self.unmapped],
                                {c.mpn: c.status for c in self.coverage if c.mpn})
            self.derate_rows = DeratingEngine(ctx).run()
        else:
            self.std = self._load_std()
            self.derate_rows = []
        self._eee()
        if self.netlist is not None:
            st = refdes_status(self.eee_lines)
            for r in self.derate_rows:
                s = st.get(r.refdes)
                if s in ("NON-COMPLIANT", "NOT-CHECKED", "WAIVED"):
                    r.eee_badge = {"NON-COMPLIANT": "EEE FAIL", "NOT-CHECKED": "EEE NOT-CHECKED", "WAIVED": "EEE WAIVED"}[s]
            self.form = generate_form(self.comps, self.topo, self.topo_prov, self.unmapped, self.resolver, self.coverage,
                                      self.p.data["net_bounds"], self.p.data["op_conditions"])
            class1 = self.std.class_id in ("level1",) or "class 1" in self.std.class_name().lower()
            self.fmea_gen = FmeaGenerator(self.comps, self.topo_prov, self.resolver, self.derate_rows, block=self.p.data["fmea"], class1=class1)
            self.fmea = self.fmea_gen.build()
        return self

    def _load_std(self) -> StandardSet:
        blk = self.p.data.get("standard") or {}
        if blk.get("id"):
            std, w = StandardSet.from_project_block(blk)
            self.warnings += w
        else:
            std = StandardSet.load(DEFAULT_STANDARD)
        return std

    def set_standard(self, std_id: str, class_id: str = "") -> None:
        self.std = StandardSet.load(std_id, class_id)
        self.p.data["standard"] = self.std.to_project_block()

    def _eee(self) -> None:
        self.requirements = Requirements(override=self.p.data["eee"].get("requirements_override") or None)
        apl = self.settings.get("apl_path", "")
        self.eee_import_reports = []
        if self.apl_import and apl and os.path.exists(apl):
            have = {(r["file"], r["file_hash"]) for r in apl_sources(self.db)}
            files = [apl] if os.path.isfile(apl) else [os.path.join(apl, f) for f in sorted(os.listdir(apl)) if f.lower().endswith((".csv", ".xlsx", ".xlsm"))]
            if any((f, sha256_file(f)) not in have for f in files):
                self.eee_import_reports = import_path(self.db, apl)
        if not self.bom:
            self.eee_lines = []
            return
        e = self.p.data["eee"]
        eng = TripleEEngine(self.db, self.requirements, e.get("profile", "class1_flight"), e.get("rad_profile"), e.get("confirmed_matches"), e.get("waivers"))
        self.eee_lines = eng.evaluate(self.bom)

    # ---------- convenience
    def summary(self) -> dict:
        return {"derating": derate_summary(self.derate_rows), "unmapped": len(self.unmapped), "blocking_inputs": len(self.form.blocking()),
                "eee": eee_summary(self.eee_lines) if self.eee_lines else None, "fmea": self.fmea.counts() if self.fmea else None}
