# User Guide - Flux Derate Analyzer

Plain-language guide for the bench / design review. Everything stays on your computer. Nothing is sent anywhere.

## 0. What this tool is (and is not)

* It **helps you check** a design: stress vs. derating limits, a draft FMEA, and BOM parts vs. your approved parts list.
* It **does not decide** anything for you. Where it does not know a number, it says **NOT-CHECKED** and tells you why. It never turns an unknown into a pass.
* Colours: **red = fail / flagged**, yellow = warning / needs your attention, green = pass, grey = not checked, blue = waived.

## 1. Start the program

Open PowerShell:

```
conda activate derate
cd C:\path\to\derating-analyzer
python run_gui.py
```

Try it first with the sample: **Project / Import -> Open project...** -> `sample_project\sample.derate.json`.
(The sample is a made-up 12 V bus -> buck -> 3.3 V -> ADC with a 1.5 V reference, a connector input and an op-amp on +/-5 V.)

If the window will not open, the same job runs without it:

```
python -m derate_cli --project sample_project\sample.derate.json --out out_sample
```

## 2. Load your design

1. Export from Altium: a **netlist** (Protel `.NET` is fine) and a **BOM** (CSV or Excel).
2. Drag the files onto the dashed box on the first tab (or use Browse). The program figures out which is which.
3. **Pin names.** A plain Protel netlist does not say which pin is VIN / GND / FB. Without pin names the tool cannot tell which pins are power pins.
   Fix: export a CSV netlist with columns `Net,RefDes,Pin,PinName`, or a small CSV `RefDes,Pin,PinName`, and add it as "Pin names". The tool shows a message on the first tab if names are missing.
4. **BOM columns.** The tool guesses which column is the part number, manufacturer, quantity and reference designators.
   If it guessed wrong press **Map BOM columns...** and pick them. Part numbers are taken from `MPN`, `Manufacturer Part Number`, `Part Number`, then `Comment`, then `Description`.
5. Set the **ambient temperature** (used for temperature derating) and your name as **Reviewer**.
6. **Save project** often. The project file keeps everything you typed or confirmed.

## 3. Tell the tool the rail voltages (Rails & Unmapped tab)

A netlist only has net *names*. A name like `VBUS` does not tell the tool the voltage, so **you** define the rails.

* Top table: one line per rail (net name or pattern like `VBUS*`, voltage, optional min/max, aliases). Edit, then press **Apply table & re-run**. You can import/export YAML or CSV.
* **Suggestions** (second table): the tool reads names like `3V3`, `+5V`, `1V8`. Select the ones you agree with and press **Accept**. Names like `Vbus`, `V_IN`, `VOUT` get **no** voltage guess - you must type it.
* **Tracer proposals** (third table): the tool follows the circuit. Example: it finds the buck regulator, the feedback divider, and works out the output voltage `Vout = Vref x (1 + Rtop / Rbot)`.
  It will **not** copy the input voltage onto a regulator output. Proposals are marked unconfirmed. Check them, then **Confirm selected proposals**. Until confirmed they are not used for checks.
* **UNMAPPED nets** (red box, bottom): nets that touch a power pin but have no rail. These parts are **not checked on those pins**. The number also shows in the status bar (bottom of the window).
  Select a net and press **Define rail for selected...**. A part that touches both known and unknown rails gets a "partially checked" note.

## 4. Fill in the missing inputs (Inputs form tab)

The form is built from **your** schematic. It lists only what this design needs, in four groups:

1. **Power Rails** - rails with no voltage yet.
2. **External Interfaces** - connector pins. The tool cannot know what the outside world connects, so type the min/max voltage.
3. **Analog Signal Bounds** - shown for information; derived from supplies (for example an op-amp output cannot go beyond its supplies).
4. **Component Absolute Maximums** - ratings the checks need (supply max, input max, common-mode range...).

Rows marked **NEEDED** block the related checks. Type the value in the *Value* column and press **Apply entered values**.
Rows marked **CONFIRM** hold a value the tool found itself (for example parsed from a datasheet). Select them and press **Confirm inferred values** only after you looked at the source.
**Edit pin roles...** lets you say what a pin does if the pin name was not clear. **Add operating condition...** lets you give a part's operating current/power/junction temperature.

## 5. Read the derating results (Derating tab)

* Pick the **standard** (NASA EEE-INST-002 is the default; MIL-STD-975 - cancelled/superseded, no numbers shipped; NAVSEA; a commercial rule-of-thumb preset) and the **class/level**.
* The summary shows PASS / WARN / FAIL / NOT-CHECKED counts.
* The **FAILURE table** at the top is sorted worst margin first. *Margin* = (allowable - applied) / allowable. Negative = over the limit.
* In the big table, each row says what was checked (which part, which net, which pin), the applied stress, the rating, the factor used, the allowable value, the data source and the voltage basis.
  **NOT-CHECKED rows show the reason** in the last column (for example "no rating entered for U4", "datasheet missing", "rail unmapped").
* The **EEE** column shows a badge when the same part fails or is unchecked on the EEE Parts tab.
* **Factors tab:** every factor, with the document/table it came from. To override a number, edit the *Active factor* (or T1/T2/Tj cap) cell. The row turns amber and says OVERRIDDEN with your value.
  *Reset selected* / *Reset ALL* put the standard values back. Overrides are saved in the project and printed in every report header.
* Export **CSV / HTML / PDF**. Reports start with an audit header: the standard, class, factor file, all overrides, input files with checksums, date, tool version.

## 6. FMEA tab (DRAFT)

> **DRAFT generator - the engineer reviews and refines; not a final signed FMEA. Connectivity can be traced but severity/system consequence need engineer judgment.**

* The tool lists failure modes for each part (short, open, drift, overstress, regulator and connector modes, rail faults) and follows the netlist to show what else would be affected.
  The text *"inferred from topology - engineer to confirm"* means exactly that.
* **S / O / D** (severity, occurrence, detection) start from defaults with a written reason (see the file `fluxderate/data/fmea_defaults.json`). Change them in the table. **RPN = S x O x D**.
* Colours: **red** RPN >= 200 (or severity >= 9, always flagged), **yellow** RPN >= 100, **green** below. Change the limits at the top and press *Apply thresholds*.
* Tag **safety-critical** nets/parts (comma separated) and press *Apply*. Severity goes up for effects that reach them. "Class 1 flight weighting" adds one severity point.
* Work through the list: edit the cells, tick **Reviewed**, add **Reviewer notes**. The **UNREVIEWED** count is always shown. Use *Add manual mode...* for failure modes the tool cannot know. *Delete*, *Merge* and *Restore* are there too.
* Your edits are saved in the project. If you change the netlist and press Run again, your edits stay, and **NEW** / **removed** rows are listed so nothing disappears quietly (*Accept NEW / removed list* when you have looked).
* Export CSV / HTML / PDF. The header shows project, netlist file and checksum, derating standard/class/overrides, parts DB sources, scoring scale, thresholds, tool version, time, reviewed/unreviewed counts and the disclaimer.

## 7. EEE Parts tab (Triple-E compliance check)

This checks every BOM line against the approved parts list **you** imported. It is a checker, not a parts picker. **If your list is wrong or incomplete, the answer is too.**
It works with only a BOM (no netlist needed).

1. **Import** your APL/AVL/FFF files (Settings -> APL path, or the buttons on this tab). Column layout is in `README.md`. The import report says how many rows loaded and which were **rejected and why**.
   The bundled `sample_project\apl_example` files are marked **EXAMPLE DATA - NOT REAL APPROVALS**. A red banner shows while example data is loaded.
2. Pick the **requirement profile** (Class 1 flight / Class 2 / Class 3 / commercial). The screening-level ranking and profile requirements are the tool's convention and are tagged [VERIFY] - edit `fluxderate/data/eee_requirements.json` to match your parts control plan.
3. Enter the **mission radiation profile** (TID requirement in krad(Si) and RDM, SEL LET, SEU/SET data required, reject ELDRS-sensitive). Blank = the radiation check is NOT-CHECKED ("requirement not entered").
4. Each line gets: **on APL?**, **screening level OK?**, **manufacturer on AVL?**, **radiation OK?** and, if it fails, **suggested alternates** from the FFF groups (suggestions only).
   *No radiation data on file* is a **FAIL** (different from a failing value).
5. The top line shows **X of Y lines compliant** and **X of Y unique part numbers compliant**. Use the Status / Failure-type filters or the drill-down list to see all lines with one problem.
6. **Low-confidence match** (for example BOM says `TPS54331DR`, list has `TPS54331`): the line stays NOT-CHECKED until you select it and press **Confirm suggested APL match**.
7. **Waiver:** select a line, fill in ID, rationale, approver and date, press **Set waiver**. The line shows blue **WAIVED**. A waived line is **not** a compliant line, and the waiver is saved in the project and printed in the reports.
8. Export CSV / HTML / PDF (same audit header, plus the "user-curated database" disclaimer).

## 8. Datasheets tab (offline)

1. In **Settings** set the **datasheet folder**. Name each PDF by the part number: `TPS54331.pdf`, `ADS8866.pdf`.
2. The tab shows **"X of Y parts have local datasheets"** with a progress bar and a list. Missing parts are red. **Export missing MPNs CSV** gives you a shopping list for the library.
   **Rescan datasheet folder** after you add files.
3. How a file is found: exact name, then ignoring dashes/case, then name tokens, and last by stripping package/tape suffixes (`...DR`, `...-EP`). That last one is **low confidence** - confirm it with **Confirm suggested file**.
4. Numbers read from a PDF appear in the lower table with the **page and the text snippet** they came from, tagged **[VERIFY - parsed from datasheet]**. They are **not used** until you **Confirm** (you can correct the value first). *Reject* deletes a wrong one.
   Scanned PDFs (pictures) cannot be read - type the numbers with **Enter values for selected part...**.
5. **Enter values for selected part...** saves manual ratings in the project. Tick *also add to the GLOBAL parts DB* to reuse them in other projects.

## 9. Settings tab

Datasheet folder, parts database file, APL path, reviewer name. **Save settings**. You can import a parts CSV into the database or export it. The tool has **no network functions** at all.

## 10. Where values come from (so you can trust the "Rating source" column)

Highest priority first: **manual entry in this project** -> **BOM column** (Rated Voltage / Power / Current / Max Temp) -> **manual entry in the global DB** -> **confirmed datasheet value** -> **generic seed value** (always tagged `[VERIFY - from datasheet]`; check your real part).

## 11. Command-line reports (no GUI)

```
python -m derate_cli --project my.derate.json --out reports
python -m derate_cli --netlist n.NET --bom bom.xlsx --rails rails.yaml --pin-names pins.csv --standard eee-inst-002 --class level1 --ambient 50 --out reports
```

Other flags: `--datasheet-root`, `--apl`, `--db`, `--profile`, `--no-pdf`, `--save-project`. `--accept-inferred` accepts **all** tracer proposals for the run (they are listed in the report header as "not individually confirmed") - use it for a quick look, not for a review.
Files written: derating CSV/HTML/PDF, failures are at the top of the CSV, `unmapped_nets.csv`, `datasheet_coverage.csv`, `datasheets_missing.csv`, `inputs_form.csv`, `fmea.*`, `eee_compliance.*`.

## 12. Troubleshooting

| Symptom | Fix |
|---|---|
| Lots of NOT-CHECKED | Normal for a first pass. Read the *reason* column; fill the Inputs form and define rails. |
| "carries no pin names" message | Add pin names (section 2, step 3). |
| Rail suggestions are blank for `VBUS` | By design - type the voltage. |
| Datasheet not found | File must be named by MPN, inside the datasheet folder (subfolders are searched). Press Rescan. |
| PDF export says PySide6 missing | `pip install PySide6`; the HTML report was still written - print it to PDF from a browser. |
| `.xlsx` BOM will not load | `pip install openpyxl` (`xlrd` for old `.xls`). Or save the BOM as CSV. |
| Numbers look wrong after changing standard | Switching the *standard* clears overrides; switching only the *class* keeps them. |
