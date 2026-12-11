import os, sys, copy
import pytest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["FLUXDERATE_SETTINGS"] = os.path.join(ROOT, "tests", "_no_settings.json")   # never touch the user's real settings
SAMPLE = os.path.join(ROOT, "sample_project")

from fluxderate.analysis import Analysis
from fluxderate.partsdb.db import PartsDB
from fluxderate.project import Project


def make_settings(tmp_path=None, apl=True, ds=True):
    return {"datasheet_root": os.path.join(SAMPLE, "datasheets") if ds else str(tmp_path or ""), "parts_db_path": ":memory:",
            "apl_path": os.path.join(SAMPLE, "apl_example") if apl else "", "reviewer_name": "pytest"}


@pytest.fixture
def sample_project():
    return Project.load(os.path.join(SAMPLE, "sample.derate.json"))


@pytest.fixture
def raw_project():
    """Sample netlist+BOM+rails.yaml only - nothing confirmed, no inferred rails stored."""
    p = Project()
    p.files.update({"netlist": os.path.join(SAMPLE, "sample_netlist.csv"), "bom": os.path.join(SAMPLE, "sample_bom.csv"), "rails": os.path.join(SAMPLE, "rails.yaml")})
    return p


@pytest.fixture
def settings():
    return make_settings()


@pytest.fixture
def run(settings):
    def _run(project, **kw):
        return Analysis(project, kw.pop("settings", settings), db=kw.pop("db", None) or PartsDB(":memory:"), **kw).run()
    return _run
