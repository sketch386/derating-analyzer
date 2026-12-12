# Flux Derate Analyzer

Offline desktop tool (Python + PySide6) for spaceflight-style derating analysis of PCB designs. Load an Altium/Protel netlist and BOM, define the rail voltages, and get per-part stress-vs-allowable checks against EEE-INST-002 (or MIL-STD-975, NAVSEA or commercial factors), a draft FMEA, an EEE (Triple-E) parts check against your own approved-parts lists, and CSV / HTML / PDF reports.

![Derating results](docs/shots/04_derating.png)

> **Disclaimer.** This is a draft engineering aid for design review. It does not replace formal derating analysis sign-off, a signed FMEA, parts-engineering approval, or the governing project parts-control requirements. Values tagged `[VERIFY]` have not been verified against the controlling document and must be checked against your copy of the standard. Everything that cannot be decided from known data is reported as `NOT-CHECKED`, never as a pass. All sample data in this repository (the sample design, demo datasheets and example APL/AVL/FFF lists) is fictional.

## Features

* **Netlist and BOM import**: Protel/Altium `.NET`, Telesis and CSV netlists; CSV/XLSX BOMs with automatic column mapping.
* **Rail mapping**: rail definitions from YAML/CSV or an editable table; rail suggestions from net names and regulator-output proposals from topology, applied only after you confirm them; an **UNMAPPED** panel for power nets with no defined rail.
* **Topology tracing**: regulator feedback dividers, op-amp output bounds, buck switch nodes, level shifters and LDOs.
* **Generated inputs form**: asks only for the values *this* schematic needs, grouped as power rails, external interfaces, analog signal bounds and component absolute maximums.
* **Derating engine**: per-part, per-pin stress vs. allowable with the standard, class, factor and rating source shown on every row; factors can be viewed and overridden (overrides are marked and reported).
* **Local datasheet database**: indexes a local folder of datasheet PDFs by part number, extracts absolute-maximum values for confirmation, and keeps confirmations in SQLite.
* **FMEA (draft)**: failure modes per component type with effect propagation along the netlist and RPN; edits persist in the project.
* **EEE Parts (Triple-E)**: BOM compliance against locally imported APL / AVL / FFF lists (screening level, manufacturer, radiation, alternates), with waivers recorded as *waived, not compliant*.
* **Reports**: CSV, HTML and PDF with audit headers (input file SHA-256, standard and factor-file hash, overrides, tool version).
* **Fully offline**: no network code exists in the package; a test checks for it.

## Screenshots

| Project / import | Rails and unmapped nets |
|---|---|
| ![Import](docs/shots/01_project_import.png) | ![Rails](docs/shots/02_rails_unmapped.png) |

| Derating results | Derating factors |
|---|---|
| ![Derating](docs/shots/04_derating.png) | ![Factors](docs/shots/05_factors.png) |

| FMEA (draft) | EEE parts check |
|---|---|
| ![FMEA](docs/shots/06_fmea.png) | ![EEE parts](docs/shots/07_eee_parts.png) |

Sample outputs from the fictional sample project are in [`docs/sample_output/`](docs/sample_output/).

## Standards

Derating factors are stored as data in `fluxderate/standards/`, and every row cites its document and table:

| Standard | File | Notes |
|---|---|---|
| NASA EEE-INST-002 (GSFC, May 2003 + Addendum 1) | `eee-inst-002.json` | Default. Factors cite section/table; class/level-specific differences are not populated |
| EEE-INST-002 wire/cable table | `eee-inst-002-wire.json` | Reference only; wires are not checked |
| MIL-STD-975 | `mil-std-975.json` | Ships with no numbers (cancelled/superseded); enter your own in the Factors tab |
| NAVSEA TE000-AB-GTP-010 | `navsea-te000.json` | `[VERIFY]` where flagged |
| Commercial rule of thumb | `commercial.json` | `[VERIFY]` where flagged |

### What each analysis tab does

The tool reads an **Altium netlist + BOM**, lets you state what every rail voltage is, traces the topology to infer what it can (always as *proposals* you confirm), and then produces three reviewable products:

| Tab | What it does | Honest scope |
|---|---|---|
| **Derating** | Per-part, per-pin stress vs. allowable (EEE-INST-002 default; MIL-STD-975, NAVSEA, commercial selectable; factors viewable/overridable) | Checks only where a voltage/rating is *known*. Everything else is `NOT-CHECKED` with a reason. |
| **FMEA (draft)** | Failure-mode table with effect propagation along the netlist and RPN | **A draft generator.** The engineer reviews and refines it. Not a signed FMEA. Connectivity is traced; severity / system consequence need engineer judgment. |
| **EEE Parts** | BOM compliance check against **your** locally imported APL/AVL/FFF lists (screening level, vendor, radiation, alternates) | A *checker*, not a selector. The answer is only as good as the database you curate. |

Everything runs **locally and offline** (no network code exists in the package; a test greps for it).

> All sample data is fictional; the example APL is clearly marked **EXAMPLE DATA - NOT REAL APPROVALS**.

## Quick start (Windows, PowerShell + conda)

```powershell
cd C:\path\to\derating-analyzer
conda create -n derate python=3.11 -y
conda activate derate
pip install PySide6 PyYAML pdfplumber openpyxl      # xlrd optional (old .xls BOMs)

python run_gui.py                                   # GUI   (or: python -m fluxderate.gui)
python run_gui.py sample_project\sample.derate.json # open the sample project directly

# no-GUI fallback: runs the same pipeline and writes CSV/HTML/PDF
python -m derate_cli --project sample_project\sample.derate.json --out out_sample

# tests
pip install pytest
python -m pytest tests -q
```

Linux/macOS are the same without the `\`. On a machine with no display set `QT_QPA_PLATFORM=offscreen`.
The datasheet folder defaults to `C:\Users\<you>\Documents\Flux Circuit Designs\Datasheets` (change it in **Settings**).
Settings and the global parts database live in `%USERPROFILE%\.fluxderate\`.

## The normal workflow

1. **Project / Import** - drop (or Browse) the netlist (Protel/Altium `.NET`, Telesis, or CSV `Net,RefDes,Pin,PinName`), the BOM (`.csv`, `.xlsx`; `.xls` optional) and optionally a rails file. Files are recognised automatically.
   *Altium note:* Protel netlists carry **no pin names**, so power pins cannot be recognised automatically. Export a `RefDes,Pin,PinName` CSV (or use the CSV netlist) and add it as "Pin names", or set pin roles by hand (Inputs tab).
2. **Rails & Unmapped** - define rail voltages (YAML/CSV import, editable table). The tool *suggests* rails from net names and *proposes* regulator outputs from topology (e.g. FB divider `Vout = Vref*(1+Rtop/Rbot)`); nothing is applied until you accept it. Nets on power pins with no rail show up in the red **UNMAPPED** panel and in the status-bar counter.
3. **Inputs form** - generated for *this* schematic, in four categories (Power Rails / External Interfaces / Analog Signal Bounds / Component Absolute Maximums). Required unknowns block the related checks. Nothing is defaulted silently.
4. **Derating** - pick standard + class, ambient and look at the RED failure table (worst margin first) and PASS/WARN/FAIL/NOT-CHECKED counts. **Factors** tab shows every factor and lets you override it (marked, stored, reported, resettable).
5. **FMEA**, **EEE Parts**, **Datasheets** - see `USER_GUIDE.md`.
6. Save the project (`*.derate.json`). It stores your rails, confirmations, manual ratings, standard/class + file hash + overrides, FMEA edits, EEE waivers and mission profile, so a reload reproduces exactly the same result.

## Package layout

```
derating-analyzer/
  run_gui.py, run_gui.bat           launchers
  derate_cli/                       python -m derate_cli  (full pipeline -> CSV/HTML/PDF, no GUI)
  fluxderate/                       all logic is GUI-free; only gui/ imports Qt widgets
    model.py units.py project.py settings.py analysis.py     Netlist/BOM model, project file, pipeline orchestration
    parser/    netlist_parser.py bom_parser.py sniff.py      Protel/Telesis/CSV netlists; BOM csv/xlsx/xls with auto column mapping
    rails/     railmap.py suggester.py                       rail definitions (YAML/CSV, wildcards, aliases) + suggest-only name patterns
    tracer/    pins.py topology.py unmapped.py               pin roles, regulator/FB-divider/op-amp/level-shifter inference, UNMAPPED finder
    formgen/   forms.py                                      dynamic per-schematic input form
    partsdb/   db.py params.py resolver.py mpn_match.py      SQLite (single source of truth) + value resolution priority + shared MPN matching
               datasheets.py pdf_extract.py apl.py           local PDF index/coverage/cache, abs-max extraction, APL/AVL/FFF import
    engine/    standards.py derating_engine.py               data-driven standards + per-pin stress engine
               fmea_engine.py triple_e_engine.py             FMEA generator/edit overlay; EEE compliance checker
    reporting/ reports.py pdfexport.py                       CSV / HTML / PDF with audit headers
    standards/ eee-inst-002.json mil-std-975.json navsea-te000.json commercial.json (+ eee-inst-002-wire.json reference table)
    data/      seed_parts.csv part_families.json eee_requirements.json fmea_defaults.json
    gui/       main_window.py tabs_a.py tabs_b.py common.py  PySide6 UI (dark theme, drag-and-drop)
  sample_project/                   fictional design: netlist, BOM, rails.yaml, datasheets/, apl_example/, sample.derate.json
  tests/                            pytest suite
  tools/                            dev scripts (rebuild standards JSON, sample project, demo PDFs, screenshots)
  docs/shots/                       GUI screenshots (offscreen render of the sample project)
```

## Data and honesty rules (how results are decided)

* **Never silently pass.** Unknown voltage, unknown rating, unmapped net, unconfirmed inference, unconfirmed datasheet value, missing APL record, unmapped factor -> `NOT-CHECKED` + a reason column.
* **Voltage basis** is shown per row: `rail map` (you defined it) / `tracer-inferred` (derived from rails you defined, e.g. op-amp output bounded by its supplies, buck SW node 0..Vin) / `user-entered`. Proposals that are *not yet confirmed* are never used by the engine.
* **Rating source** is shown per row and carries its tag. Priority: project manual entry > BOM column > global DB manual entry > **confirmed** parsed datasheet > seed generic.
  Seed values are tagged `[VERIFY - from datasheet]`; parsed ones `[VERIFY - parsed from datasheet]` until you confirm them (who/when stored in SQLite).
* **Datasheets**: exact filename -> normalised -> token -> suffix-stripped (low confidence, needs your confirmation). MPN is read from the BOM columns `MPN`, `Manufacturer Part Number`, `Part Number`, then `Comment` / `Description`.
* **Derating math** (mirrors the verified Flux Academy tool): `allowable = factor x rated`; film/wirewound power uses `f x rated x (T2-Ta)/(T2-T1)`; junction = `min(f x Tjmax, Tj cap, Tjmax-40)`; resistor voltage also capped at `sqrt(P_derated x R)` (EEE-INST-002 R1 Table 4 note 2). `WARN` if applied > 0.9 x allowable (configurable), `FAIL` if > allowable.
* **Standards** are JSON in `fluxderate/standards/`; each row cites document + table. Rows without a verified number have `factor: null` and `[VERIFY]`. The project stores the standard id, class, file hash, a snapshot and all overrides; a changed file on disk raises a warning but the stored snapshot wins.
* **Audit headers** (CSV `# key: value` lines, HTML and PDF): project, files + SHA-256, standard/class/factor-file hash, overrides (with the standard value), parts-DB sources, ambient/thresholds, tool version, timestamp, disclaimers.

## EEE (Triple-E) APL import schema

Configurable local file or folder (Settings -> "APL/AVL/FFF file or folder"; CSV or `.xlsx`). Column names are matched flexibly; the canonical set is:

| Table (file/sheet name hint) | Columns |
|---|---|
| **APL** (`APL*.csv`) | `MPN` *(required)*, `Manufacturer`, `Category`, `Screening Level`, `TID krad(Si)`, `SEL Threshold LET`, `SEU Data Ref`, `SET Data Ref`, `ELDRS`, `Approved` (Y/N), `Approved Date`, `Approval Document`, `FFF Group`, `Substitutes`, `Notes`, optional `Example` (Y marks example rows) |
| **AVL** (`AVL*.csv`) | `Manufacturer` *(required)*, `CAGE`, `Approved`, `Notes` |
| **FFF** (`FFF*.csv`) | `Group ID`, `MPN`, `Notes` |

The import report lists rows loaded and rows **rejected with the reason** (e.g. non-numeric TID). Re-importing an unchanged file (same SHA-256) is skipped. `sample_project/apl_example/` is a tiny **EXAMPLE** set - *not real approvals*.

Check results per BOM line: `PASS / FAIL / NOT-CHECKED` per check with a reason code:
`NOT_ON_APL`, `APL_NOT_APPROVED`, `MATCH_UNCONFIRMED`, `MPN_GUESSED`, `NO_MPN`, `APL_EMPTY`, `SCREENING_INSUFFICIENT`, `SCREENING_UNRECOGNIZED`, `SCREENING_MISSING`, `MFR_NOT_APPROVED`, `MFR_MISSING`, `AVL_EMPTY`,
`NO_RADIATION_DATA` (data missing = FAIL, distinct from fail-by-value), `TID_BELOW_REQUIREMENT`, `SEL_BELOW_REQUIREMENT`, `ELDRS_SENSITIVE`, `RAD_PROFILE_MISSING`, `RAD_NOT_REQUIRED`, `NOT_CHECKED_UPSTREAM`.
A **waived** line (ID, rationale, approver, date) shows as WAIVED - **waived is not compliant**.

## FMEA scope statement

The generator enumerates failure modes per component type (short / open / drift / overstress linked to the derating results / power modes / regulator modes / connector modes) and propagates effects along the netlist dependency graph (supply, reference, FB, EN, series signal paths).
System-level text is always marked *"inferred from topology - engineer to confirm"*. S/O/D values are **suggested defaults with a written rationale** (`fluxderate/data/fmea_defaults.json`, editable), raised for Class 1 flight and for nets/parts you tag safety-critical.
Detection scores assume no dedicated BIT. **The output is a starting point for an engineering review, not a signed FMEA.** Edits (S/O/D, text, reviewed flag, notes, manual rows, deletes, merges) persist in the project and survive regeneration; new/removed rows are shown.

## Test results

`python -m pytest tests -q` -> **144 passed** (Python 3.12, PySide6 offscreen). Coverage: parsers (Protel/Telesis/CSV, BOM csv/xlsx variants), rails + suggester + unmapped, tracer (regulator not inheriting input, FB divider = 3.328 V, op-amp bounds, level shifter/LDO boundaries), form generator,
derating math hand-checks (e.g. film resistor 0.1 W at 94 C -> 0.03 W), standards/overrides/reload, PDF extraction + confirmation flow + SQLite persistence, FMEA (enumeration, propagation on the 12V->buck->3V3->ADC chain, RPN, persistence, exports),
EEE (each check + edge cases, grouping, waivers, import report, BOM-only), GUI (offscreen interaction), CLI, **offline guard** (no network imports/usage anywhere) and a leftover-scan for the cancelled Excel export.

## Known caveats

* Factors in `eee-inst-002.json` come from the previously verified Flux Academy tables and cite section/table, but I could not re-verify them against the NASA document offline. **Class/level-specific differences are not populated** (class is recorded in reports; `by_class` entries are supported). Rows with `[VERIFY]` (e.g. aluminium electrolytic) have no factor.
* **MIL-STD-975 ships with no numbers** (cancelled/superseded; could not be sourced offline) - enter yours in the Factors tab. NAVSEA and "commercial rule of thumb" rows carry `[VERIFY]` where flagged.
* Screening-level ranking (COTS < up-screened < Level 3 < Level 2 < Level 1 plus aliases like JANS, QML-V, S) and the per-profile requirements are a **convention of this tool, tagged [VERIFY]**; edit `fluxderate/data/eee_requirements.json` (or project override) to match your parts control plan.
* PDF abs-max extraction is conservative text parsing; always review. Scanned (image-only) PDFs are not read (no OCR).
* Series resistors on signal paths are `NOT-CHECKED` ("enter I_op") because dc drop depends on load current.
* The wire/AWG table (`eee-inst-002-wire.json`) is reference data only; wires/cables are not checked.
* PDF export uses Qt's text engine (simple tables). HTML reports can be printed to PDF from a browser if you prefer.
* Tested on Linux (offscreen Qt); not run on a physical Windows machine from this environment - the code is OS-neutral and avoids platform-specific calls.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
