"""App settings persisted as JSON (datasheet root, parts DB path, APL path ...). Local file only."""
from __future__ import annotations
import json, os
from typing import Any, Dict

DEFAULTS: Dict[str, Any] = {
    "datasheet_root": os.path.join(os.path.expanduser("~"), "Documents", "Flux Circuit Designs", "Datasheets"),
    "parts_db_path": os.path.join(os.path.expanduser("~"), ".fluxderate", "parts.sqlite"),
    "apl_path": "",              # file or folder with APL/AVL CSV/xlsx exports
    "reviewer_name": "",
    "last_project_dir": "",
}


def settings_path() -> str:
    return os.environ.get("FLUXDERATE_SETTINGS", os.path.join(os.path.expanduser("~"), ".fluxderate", "settings.json"))


def load_settings(path: str = "") -> Dict[str, Any]:
    p = path or settings_path()
    s = dict(DEFAULTS)
    try:
        s.update(json.load(open(p, encoding="utf-8")))
    except Exception:
        pass
    return s


def save_settings(s: Dict[str, Any], path: str = "") -> str:
    p = path or settings_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(s, open(p, "w", encoding="utf-8"), indent=1)
    return p
