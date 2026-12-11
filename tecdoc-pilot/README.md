# TecDoc visual extraction

## Use the desktop collector

1. Double-click [Start TecDoc Collector.cmd](Start%20TecDoc%20Collector.cmd). The app uses the installed Python and Windows OCR with English and Russian.
2. Paste the brand and article into the form. Check the data types you want. Open one of those tabs in the visible 1920 × 1080 Autopoisk Remote Desktop window.
3. Click **Collect**. The app reads the visible tab and saves its CSV and JSON. For more rows, scroll in TecDoc until at least two complete rows overlap the previous view, then click **Collect** again. If the heading is off-screen, you can check just that data type.
4. Click **Open exports** to see the files. **New collection** starts a separate export folder, which is useful when capturing the same article again.

The app temporarily hides its own window to capture Autopoisk as displayed. Keep other windows clear of the catalog. Review the rows marked `needs_review` against their saved source images.

## Capture the tab you opened

Open an article in Autopoisk and choose **Technical Details**, **Original Information**, **Applicability**, or **Analogues**. Leave the session visible at 1920 × 1080 and place the pointer outside the table so hover highlighting does not obscure a row.

[capture-open-view.mjs](capture-open-view.mjs) exposes `captureOpenView(sky, directory, name)` in the Codex Windows computer-use runtime. It saves the currently visible Autopoisk window as a JPEG. You choose the tab and scroll yourself. For a table longer than the screen, keep at least two complete rows visible across each adjacent pair of frames. Use one directory per article and choose new capture names, such as `fitment-01` and `fitment-02`.

Export one screen or a set of overlapping screens with [open_screen.py](open_screen.py). For example, from this directory:

```powershell
python -B .\open_screen.py oe .\replay\captures\oe.jpeg --article 02.30.175 --out .\exports\02.30.175-oe
python -B .\open_screen.py fitment .\replay\captures\fitment-01.jpeg .\replay\captures\fitment-02.jpeg .\replay\captures\fitment-03.jpeg --article 02.30.175 --out .\exports\02.30.175-fitment
```

Tab options are `technical`, `oe`, `fitment`, and `analogues`. Each command writes an Excel-readable UTF-8 CSV and a JSON file. The result covers the submitted views. The parser stops if the expected table cannot be read or consecutive captures lack an unambiguous overlap. The `needs_review` column highlights uncertain OCR, and the alternative readings and source frame help check it. Text such as article numbers with leading zeroes should be imported into Excel as text.

The open-screen exporter uses layout and OCR rules. The sample exports in `open-screen-example` use the TRUCKTEC benchmark screenshots without its article-specific OCR corrections. Layout variants and new articles still need validation.

## Original pilot

Source: Autopoisk Remote Desktop, OE search `2113209313`, TRUCKTEC AUTOMOTIVE `02.30.175`. The output is [2113209313.json](2113209313.json). It contains six OE references, 44 application rows, two article identifiers/descriptions plus two technical criteria, and 12 entries from the article's analogue tab.

### Reproduce the benchmark extraction

From this directory, run:

```powershell
python .\parse.py
```

The parser uses Python 3 and the Windows OCR engine with English and Russian OCR support. It reads the included 1920 × 1080 JPEG window captures and runs locally. `--raw --output raw.json` produces OCR without the corrections. The reviewed run applies [review.json](review.json), which records the observed OCR value and the text confirmed from the matching screenshot. If a reviewed input value changes, the parser stops so the new image can be checked.

### Replay the benchmark's live capture

[capture-replay.mjs](capture-replay.mjs) drives the lookup, tabs, scrollbar drags, and capture saves through Codex's Windows computer-use runtime. Put the open Autopoisk session at the top of a TecDoc screen with the article search field visible and Similar unchecked. Use the same full-screen 1920 × 1080 layout.

In the computer-use Node session, import the module and call `beginCapture(sky, captureDirectory)` with a fresh output directory. It displays the initial frame. Inspect the displayed frame and call `advance(confirmedView)` on the returned object once per observed view, using the matching `expectedView` label. Each call saves the required frame or performs the queued input and shows the resulting screen for inspection. Stop if that screen differs from the expected view. The capture is finished when `expectedView` is null.

The [live replay output](replay/2113209313.json) was produced from seven fresh frames in `replay/captures`. To rerun OCR on those frames:

```powershell
python .\parse.py --captures .\replay\captures --output .\replay\2113209313.json
```

### Benchmark capture layout

The original benchmark captures were taken by controlling the live Remote Desktop window. The replay uses the same frame layout:

- `technical.jpeg` and `oe.jpeg` show the complete Technical Details and Original Information panels.
- `fitment-01.jpeg` shows the top of the application table. `fitment-02.jpeg` is an overlapping view farther down. `fitment-03.jpeg` reaches the bottom and overlaps the middle frame. Drag the outer scrollbar.
- `analog-01.jpeg` shows the top of the analogue tab. `analog-04.jpeg` shows the last complete rows, with Dr!ve+ and MATRIX PRO overlapping the first frame. Scroll the outer page down to expose the full results pane, then drag the results pane's scrollbar to the bottom.

The parser reads fitment cells by column, joins consecutive frames by row overlap, and checks the expected row counts. The analogue row boundaries are configured for these captures. Vehicle variants with the same name and different power remain separate rows. Every row points to its source capture. Analogue entries represent catalog candidates for the selected article and retain the category and visible criteria.
