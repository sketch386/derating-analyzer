import os, shutil
import pytest
from conftest import SAMPLE, make_settings
from fluxderate.analysis import Analysis
from fluxderate.model import Component
from fluxderate.partsdb import pdf_extract
from fluxderate.partsdb.datasheets import DatasheetIndex, coverage, ensure_parsed
from fluxderate.partsdb.db import PartsDB
from fluxderate.partsdb.mpn_match import MatchIndex, normalize_mpn, quick_match, strip_suffixes
from fluxderate.partsdb.resolver import ParamResolver
from fluxderate.project import Project
from fluxderate.reporting import reports as R

DS = os.path.join(SAMPLE, "datasheets")


# ---------------------------------------------------------------- MPN matching (shared by datasheet + APL)
def test_match_levels_in_priority_order():
    ix = MatchIndex(use_tokens=True)
    for n in ("TPS54331", "tps-54331-ep", "LM358 datasheet rev B"):
        ix.add(n, n)
    assert ix.lookup("TPS54331")[0].level == "exact"
    m = ix.lookup("TPS54331-EP")[0]
    assert m.level in ("exact", "normalized")
    assert ix.lookup("TPS54331DR")[0].level == "suffix" and ix.lookup("TPS54331DR")[0].needs_confirmation
    assert ix.lookup("LM358")[0].level == "token"
    assert ix.lookup("NOTHING123") == []


def test_normalization_and_suffix_stripping():
    assert normalize_mpn(" tps 54331-dr ") == "TPS54331DR"
    assert "TPS54331" in strip_suffixes("TPS54331DR")


def test_exact_match_is_not_flagged_for_confirmation():
    ix = MatchIndex(); ix.add("SS34", "x")
    assert not ix.lookup("ss34")[0].needs_confirmation


# ---------------------------------------------------------------- datasheet folder + coverage
def test_datasheet_index_and_coverage_levels(tmp_path):
    idx = DatasheetIndex(DS)
    cov = {c.mpn: c for c in coverage(idx, {"ADS8866": ["U2"], "TPS54331DR": ["U1"], "NOPE-1": ["U9"]})}
    assert cov["ADS8866"].status == "found" and cov["ADS8866"].level == "exact"
    assert cov["TPS54331DR"].status == "needs_confirmation" and cov["TPS54331DR"].path.endswith("TPS54331.pdf")
    assert cov["NOPE-1"].status == "missing"


def test_coverage_summary_and_missing_export(sample_project, run, tmp_path):
    a = run(sample_project)
    assert R.coverage_summary(a) == "2 of 10 parts have local datasheets"
    path = R.coverage_csv(a, str(tmp_path / "m.csv"), missing_only=True)
    txt = open(path, encoding="utf-8").read()
    assert "OPA277UA" in txt and "ADS8866" not in txt.split("\n", 1)[1]


def test_rescan_picks_up_new_pdf(tmp_path):
    idx = DatasheetIndex(str(tmp_path))
    assert idx.find("OPA277UA") == []
    shutil.copy(os.path.join(DS, "BSS138.pdf"), tmp_path / "OPA277UA.pdf")
    assert idx.rescan() == 1 and idx.find("OPA277UA")[0].level == "exact"


# ---------------------------------------------------------------- PDF parsing
def test_pdf_extraction_gives_page_snippet_confidence():
    vals, backend = pdf_extract.extract_from_pdf(os.path.join(DS, "BSS138.pdf"))
    d = {v.param: v for v in vals}
    assert d["Vds_max"].value == 50 and d["Vgs_max"].value == 20 and d["Id_max"].value == pytest.approx(0.22) and d["Pd_max"].value == pytest.approx(0.36)
    assert d["Vds_max"].page == 1 and "50" in d["Vds_max"].snippet and d["Vds_max"].confidence in ("high", "medium", "low")


def test_parsed_values_are_unconfirmed_until_user_confirms(settings):
    db = PartsDB(":memory:")
    ensure_parsed(db, "BSS138", os.path.join(DS, "BSS138.pdf"))
    pv = [r for r in db.get_params("BSS138") if r["source"] == "parsed_datasheet"]
    assert pv and all(r["confirmed"] == 0 for r in pv)
    comp = Component(refdes="Q1", mpn="BSS138", category="transistor")
    res = ParamResolver(db, {})
    assert res.get(comp, "Vds_max") is None or res.get(comp, "Vds_max").source != "parsed_datasheet"     # not used yet
    assert res.unconfirmed(comp, "Vds_max")["value"] == 50
    db.confirm_param("BSS138", "Vds_max", "parsed_datasheet", "tester")
    v = ParamResolver(db, {}).get(comp, "Vds_max")
    assert v.value == 50 and v.source == "parsed_datasheet" and "confirmed" in v.label()
    row = [r for r in db.get_params("BSS138") if r["param"] == "Vds_max" and r["source"] == "parsed_datasheet"][0]
    assert row["confirmed_by"] == "tester" and row["confirmed_at"]


def test_cache_by_hash_and_mtime_avoids_reparse(monkeypatch):
    db = PartsDB(":memory:")
    p = os.path.join(DS, "BSS138.pdf")
    ensure_parsed(db, "BSS138", p)
    calls = []
    monkeypatch.setattr("fluxderate.partsdb.datasheets.extract_from_pdf", lambda path: calls.append(path) or ([], "x"))
    r = ensure_parsed(db, "BSS138", p)
    assert r["cached"] is True and calls == []
    ensure_parsed(db, "BSS138", p, force=True)
    assert calls == [p]


def test_sqlite_records_pdf_path_hash_and_parse_date():
    db = PartsDB(":memory:")
    ensure_parsed(db, "BSS138", os.path.join(DS, "BSS138.pdf"))
    part = db.get_part("BSS138")
    assert part["pdf_path"].endswith("BSS138.pdf") and len(part["pdf_hash"]) == 64 and part["parsed_date"] and part["parse_status"] == "parsed"


# ---------------------------------------------------------------- DB + resolver priority and persistence
def test_seed_values_are_tagged_verify():
    db = PartsDB(":memory:")
    comp = Component(refdes="U4", mpn="", category="ic", value="OPA277UA")
    assert any(r["source"] == "seed_generic" for r in db.con.execute("SELECT * FROM param_values").fetchall())
    seeds = [dict(r) for r in db.con.execute("SELECT * FROM param_values WHERE source='seed_generic'")]
    assert seeds and all("VERIFY" in (s["note"] or "") for s in seeds)


def test_priority_project_manual_over_global_over_seed():
    db = PartsDB(":memory:")
    comp = Component(refdes="Q1", mpn="XYZ1", category="transistor")
    db.set_param("XYZ1", "Vds_max", 30, "manual_entry")
    assert ParamResolver(db, {}).get(comp, "Vds_max").value == 30
    pp = {normalize_mpn("XYZ1"): {"Vds_max": {"value": 20, "unit": "V", "note": "n"}}}
    assert ParamResolver(db, pp).get(comp, "Vds_max").value == 20
    assert ParamResolver(db, pp).get(comp, "Vds_max").source == "project_manual"


def test_missing_part_param_is_none_not_default():
    comp = Component(refdes="U9", mpn="UNKNOWN-PART", category="ic")
    assert ParamResolver(PartsDB(":memory:", load_seed=False), {}).get(comp, "Vcc_max") is None


def test_project_values_persist_and_can_be_promoted_to_global_db(sample_project, tmp_path):
    from fluxderate.gui.tabs_b import save_manual_values

    class W:     # minimal window double
        project, db, settings = sample_project, PartsDB(str(tmp_path / "g.sqlite")), {"reviewer_name": "me"}
    save_manual_values(W, "TPS54331DR", {"Vcc_max": 28.0}, to_global=True)
    path = str(tmp_path / "p.derate.json"); sample_project.save(path)
    assert Project.load(path).data["part_params"]["TPS54331DR"]["Vcc_max"]["value"] == 28.0
    g = [r for r in W.db.get_params("TPS54331DR") if r["source"] == "manual_entry"]
    assert g and g[0]["value"] == 28.0 and g[0]["confirmed"] == 1
    W.db.close()
    db2 = PartsDB(str(tmp_path / "g.sqlite"))           # survives reopening: SQLite is the single source of truth
    assert [r["value"] for r in db2.get_params("TPS54331DR") if r["source"] == "manual_entry"] == [28.0]


def test_csv_import_export_roundtrip(tmp_path):
    db = PartsDB(":memory:", load_seed=False)
    db.set_param("AAA1", "Vcc_max", 12.0, "manual_entry")
    p = str(tmp_path / "x.csv"); db.export_params_csv(p)
    db2 = PartsDB(":memory:", load_seed=False)
    assert db2.import_params_csv(p) >= 1 and db2.get_params("AAA1")[0]["value"] == 12.0


def test_datasheet_missing_flag_reaches_form_and_not_checked_reason(sample_project, run):
    a = run(sample_project)
    it = next(i for i in a.form.items if i.id == "part:OPA277UA:Vcm_max")
    assert it.datasheet == "missing" and "datasheet" in it.reason.lower()
