# GS suspension parts catalog

Search GS suspension parts, compare supplier references, and review original equipment (OE) numbers.
The local app saves edits and review history in `data/catalog.sqlite3`.

[Quick start](#quick-start) · [Search and review](#search-and-review) · [Assemblies](#compressor-assemblies) · [Imports](#import-data) · [Collection](#collect-supplier-data) · [Photos](#restore-and-convert-photos) · [Evidence](#record-evidence) · [Tests](#run-tests)

## Quick start

Use **Python 3.11 or newer**. Run all commands in PowerShell from the project root, the folder containing `catalog` and `data-collection`.

### 1. Install dependencies once

```powershell
python -m pip install -r catalog/requirements.txt
```

This covers the Flask app, Waitress, and workbook imports. HTMX 2.0.8 and Alpine CSP 3.15.8 are bundled in `catalog/static`. No frontend build is required.

### 2. Check for the database

- **Already have `data/catalog.sqlite3`?** Skip to step 3.
- **Starting from workbooks?** Put the factory order and supplier workbooks in `data/source`. [Import the workbooks](#factory-and-supplier-workbooks) with the command below.
- **Only have supplier captures?** You can [browse the photos on another machine](WORK-MACHINE.md). To run the app, bring over the database or the source workbooks.

```powershell
python catalog/catalog.py seed
```

### 3. Start the catalogue

```powershell
python catalog/catalog.py serve
```

Open **[http://127.0.0.1:8765/](http://127.0.0.1:8765/)**. Keep PowerShell open while using the catalogue. Press **Ctrl+C** to stop it.

The server enables SQLite write-ahead logging (WAL) so readers can keep browsing during writes. Keep the database on a local disk. For a live backup, use SQLite's backup API. Before copying the database file alone, close the server and any importers and check that no nonempty `catalog.sqlite3-wal` file remains. Never delete the WAL file manually.

If port 8765 is busy, use [port 8766](http://127.0.0.1:8766/) instead.

For office editing, keep the local server running and start a separate listener with `python catalog/catalog.py serve --port 8766 --edit-lan 192.168.1.136/24`. Everyone on that subnet can view and edit the same database without a password at [the office address](http://192.168.1.136:8766/). Reviews use the server account. Stop the separate listener to end sharing.

```powershell
python catalog/catalog.py serve --port 8766
```

For another database, put `--db` before the command, as in `python catalog/catalog.py --db data/copy.sqlite3 serve`.

## Search and review

| Action | How |
| --- | --- |
| Search | Press **/** and enter a GS or supplier code, OE or aftermarket number, vehicle, or chassis. |
| Browse filtered articles | Press **←** or **→** to keep the current tab as you move between articles. |
| Inspect evidence | Expand a source. In **OE Source**, follow an article link to see the factory OE behind a match. |
| Save a GS value | Choose **Add** or **Edit** in the relevant tab. The new value replaces the displayed observation and preserves the source evidence. |

GS technical fields, OE numbers, photos, and applications initially come from the factory order, YOUKEY, and Linyi Tianyi.

### Approve a link or compare parts

**To add an aftermarket article manually**, open **Aftermarket** and choose **+ Add aftermarket article**. Enter one number and select or type a brand. Save as **Approved** or choose **Pending** for later review. The optional note can record your source. The entry belongs to the current GS article and leaves its OEs unchanged.

**To decide on a link only**, use **✓** or **×** in **Aftermarket**. You can add a note. These buttons leave GS OE numbers unchanged.

**To bring over OE numbers**, follow these steps.

1. Open an aftermarket article number to compare the two parts.
2. Check the selection. Direct supplier OEs start selected. Select shared Voltage references individually. Miessler utility numbers are for matching only.
3. Confirm the match. This approves the aftermarket link only.
4. Review each new number separately in **OE**. Existing OE decisions stay in place.

Use **Reopen** to reconsider a link or OE. Earlier notes remain in history. The local app records the server account as reviewer.

Rejecting, reopening or archiving an aftermarket link removes its active references. When an imported OE loses its last approved source and has no factory support, it disappears from Pending, search and counts. Approved OEs stay visible with a **⚠ No active source** warning. Restoring the link restores its support and clears the warning. Manual entries and rejected OE decisions are preserved.

Use **Match anyway** in the aftermarket list or comparison view to approve an automatically archived link without restoring its former OE numbers. The manual match survives automatic rematching. **Reopen** returns the link to automatic matching.

Selectable OEs preview the GS brand family and uppercase number without separators. For example, Audi and VW share VAG, and Hyundai and Kia share HYUNDAI/KIA. Hover over the proposal to see the supplier spelling. The original evidence is retained. Existing GS OEs, including rejected numbers, are checked by compatible make and number regardless of case or separators. Adding proposals leaves existing entries unchanged.

### Read the match evidence

| Indicator | Meaning |
| --- | --- |
| **Factory** (blue) | The number came from the factory order, YOUKEY, or Linyi Tianyi. The badge survives rejection and edits to the brand or formatting. |
| **Voltage only** | All active aftermarket records come from the Voltage catalogue. They can span several brands. |
| Cross count | Includes unconfirmed candidates. |
| Red number | A former supporting reference. |
| Archived row | The last supporting number disappeared. The row leaves active counts, search, and approval. Restoring support reactivates the claim with its history. |

Direct OE matching requires active factory evidence. A valve block or air spring can also match through a classified assembly OE or a confirmed parent link. Part type, position, and make restrictions still apply.

Only `GS repair kits Quotation 0904.XLSX` excludes the air spring itself. Its OE cells are stored in `repair_kit_cell` for audit only. In Linyi Tianyi's air spring catalogue, “repair kit” describes the replacement spring itself, so its OE numbers remain eligible. A direct Voltage order-code link survives loss of its last OE overlap.

**OE Source** shows the original import and other articles listing the number. Shared Voltage listings and Miessler utility references are marked separately. Direct order-code listings that never shared an OE keep their independent source.

## Compressor assemblies

On a valve block or air spring, open **OE numbers**. Use **Assembly** for a number identifying the complete assembly, **✓** for a direct component OE, or **×** for an invalid reference. Leave uncertain numbers pending. Review aftermarket parts independently. For air springs, **Manage links** shows candidate struts sharing an assembly number. Select only numbers with a clear parent and keep unresolved references in **Unlinked**.

The **OE numbers** tab has three tables for valve blocks. **Direct** includes unclassified numbers for review. **Assembly** shows references linked to a parent. **Unlinked** holds assembly references without a parent, including pending reviews. In that table, **✓** approves the assembly classification and **Direct** approves the number as a direct replacement. Follow a suggested parent to review the relationship or use **Manage link** to change an existing selection.

You can check a valve with no direct OEs or with a missing parent. Use the **Unlinked assembly OEs** filter to revisit unresolved numbers. They remain searchable and eligible for valve matches. A newly classified OE links automatically when the only matching parent is already confirmed. Saving compressor OEs and running a full rematch refresh suggestions.

After imports, refresh candidate links. Repeating discovery preserves review history.

```powershell
python catalog/assemblies.py
```

1. Open [Assemblies](http://127.0.0.1:8765/assemblies) to see compressor and valve block pairs, decisions, and unlinked valve blocks.
2. Check factory applications and variants against component listings, shared OEs, and indirect aftermarket references.
3. In either article’s **Assemblies** tab, select **only the shared numbers that identify the complete compressor**. Confirm the link.

The selected references appear on the parent compressor. Valve searches route through that parent. Other numbers and source claims stay unchanged. Reopen the link to restore the original display.

## Import data

### Corporate brand names

Put the corporate brand workbook in `data/source/Брендс.xlsx`. The first sheet must have `Наименование` in A1 and one name per row in column A. The seed command imports it when present. To refresh only this dictionary, run

```powershell
python catalog/catalog.py import-brands
```

The database stores each distinct name with its first source cell and workbook revision. The import skips blanks and `<>`. A failed import leaves the previous dictionary in place.

`GET /api/articles/<code>` adds `corporate_brand` beside `brand` on each OE and aftermarket reference after assembly routing. The source brand, editor, matching rules and review status stay unchanged. A mapped name does not approve a reference. A missing or ambiguous match returns `null` for review before upload.

OE names prefer the catalogue's broader families where available. For example, Audi and VW map to `VAG`. Hyundai, Kia, HYUNDAI/KIA, HUYNDAI and Nuyindas map to `Hyundai-Kia`. Aftermarket names use the workbook spelling, such as `PnevmoPro` for Pnevmo-Pro. Upload scripts can reuse `corporate_brands.BrandMap(db).resolve(brand, oe=True)` with `oe=False` for aftermarket brands.

### Factory and supplier workbooks

**Back up `data/catalog.sqlite3` before importing a new order revision.** The `Общий` sheet in `Сводная запрос пневма исходник.xlsx` supplies the GS articles.

```powershell
python catalog/catalog.py seed
```

- Rows match by supplier and exact code after normalizing case, character width, and whitespace.
- Each observation records the workbook, sheet, cell, and revision hash. Unchanged files deduplicate. Changed files append observations so conflicting revisions remain available.
- The rubber-sleeve quotation is a component source. Map it explicitly to a GS article before attaching references.
- Workbook imports report evidence. They do not confirm replacement or fitment.

Claim IDs connect evidence and reviews to `tech_info`, `original_cross_reference`, `aftermarket_cross_reference`, and `application`. Cross-reference brands may be blank.

### Upgrade an existing database and attach photos

```powershell
python catalog/catalog.py structure
```

This upgrades the tables in place and attaches photos from matching `.xlsx` rows. It skips pictures spanning multiple rows.

The seed command reads vertically merged YOUKEY OE, specification and application cells and records the shared range. It attaches single-cell compressor and air spring photos from the exact supplier code row. To add missing shared fields and their legacy photos to an existing catalogue, run

```powershell
python catalog/catalog.py backfill-youkey
```

YOUKEY codes can occupy separate lines in either the order or the supplier workbook. The importer keeps whole-cell matches and also matches complete code lines, including parenthesized aliases. Suffixes remain significant. A new match with conflicting left/right positions is reported and skipped.

To recover only rows missed by whole-cell matching in an existing database, run

```powershell
python catalog/catalog.py backfill-youkey --multiline
```

This writes supplier evidence and matching legacy photos. Review new candidates before approval, especially when a supplier lists opposite-side OE numbers. OE cells from the 0904 repair-kit quotation remain audit-only.

To refresh all legacy YOUKEY photos independently, run

```powershell
python catalog/legacy_photos.py
```

### Match saved supplier captures

After copying [collector outputs](#copy-results-back) to the catalogue machine, run the local matcher.

```powershell
python catalog/catalog.py rematch
```

It indexes saved products, including unlinked ones, and checks compatible GS articles using local captures, database evidence, and imported Voltage listings. Repeat runs preserve decisions and avoid duplicate links. No supplier website is queried.

### Import Voltage

```powershell
python catalog/catalog.py import-voltage
```

This reads parsed captures and local photos from `data-collection/voltage/csv` and joins on the order’s Voltage code. Each observation retains its capture and CSV record. Unchanged imports deduplicate. Crosses are reported candidates, and listing photos keep the brand and article number.

### Import only Arnott and Bilstein

Preview matches first.

```powershell
python catalog/catalog.py import-specialists --dry-run
```

To save candidates, run the import without `--dry-run`.

```powershell
python catalog/catalog.py import-specialists
```

The importer compares GS OEs with saved JSON reference tables and checks part type, axle, and side where known. It retains supplier specifications, vehicle rows, available local photos, the full OE table, and the references that supported the match.

### Import a transfer manifest

Replace the two paths and sample GS code to preview one article. Remove `--dry-run` to save candidates.

```powershell
python catalog/import_collection.py MANIFEST.csv CONFLICT_DIRECTORY --gs-code AVB0002 --dry-run
```

Miessler imports accept older individual pages and current per-OE results.

## Collect supplier data

### 1. Build queues on the catalogue machine

```powershell
python catalog/catalog.py queues
```

This rebuilds six `oems.txt` files from eligible GS OEs. Existing eligible numbers keep their order. The queues include alternatives even for articles that already have crosses.

| Supplier | Coverage |
| --- | --- |
| [SACHS](data-collection/SACHS/README.md) | Struts via ZF Aftermarket |
| Bilstein | Struts, air springs, and compressors |
| Arnott, Miessler, [AIC](data-collection/aic/README.md), [FEBI](data-collection/FEBI/README.md) | All four types, including valve blocks |

### 2. Prepare the collection machine

Install Chrome and the Python packages below. Copy the supplier scripts and queues. If copying individual supplier folders, include `data-collection/collection_run.py` in their parent directory.

```powershell
python -m pip install selenium beautifulsoup4 requests Pillow
```

### 3. Run the suppliers you need

Each line runs independently. Use **PowerShell 7** for the AIC JSONL redirect.

```powershell
python data-collection/Arnott/main.py
python data-collection/Bilstein/main.py
python 'data-collection/Miessler Automotive/main.py' --headless
python data-collection/FEBI/main.py
python data-collection/SACHS/main.py
python data-collection/aic/main.py --oems data-collection/aic/oems.txt > aic-parts.jsonl
```

- **Miessler** reads the adjacent `oems.txt`. Use `--oems FILE` for another queue or repeat `--oem NUMBER` for individual lookups.
- **Arnott** searches unchecked OEs even when saved articles already mention them.
- **Voltage** uses distributor codes in `data-collection/voltage/articles.txt` and reuses matching pages. Collect pages first, then export CSV and photos. Add `--offline` to the parser to export links and embedded photos without network requests.

```powershell
python data-collection/voltage/main.py
python data-collection/voltage/parser.py
```

### Copy results back

Git excludes collection outputs. Copy these items back to their matching supplier folders. The AIC command above writes `aic-parts.jsonl` in the project root.

| Supplier | Keep |
| --- | --- |
| Arnott | `pages`, `images`, `.arnott-progress.json` |
| AIC | `pages`, `images`, and any redirected JSONL file |
| Bilstein and Miessler | `results`, `pages`, `images` |
| FEBI and SACHS | The entire `results` folder, including article captures and photos |
| Voltage | `pages` and the exported `csv` folder |

[Import Voltage](#import-voltage) if collected, then [rematch saved captures](#match-saved-supplier-captures) and [refresh assemblies](#compressor-assemblies).

### Check results and retry

Collectors print counts, estimated time remaining, and the timestamped JSON report path. Look in `results/diagnostics` or `diagnostics` under a custom output directory. This folder also holds `collection.log` and the latest HTML and screenshot for browser failures.

Each run keeps a separate report. Check its `results` entries before retrying.

| Outcome | Next step |
| --- | --- |
| `failed`, `unconfirmed` | Retry first. |
| `interrupted`, `not_attempted` | Resume unfinished work. |
| `review` | Inspect the candidate matches. |
| `no_match` | The lookup completed without finding a matching product. |

### Resume Arnott across two machines

1. Copy the other machine’s pages and images. Keep its checkpoint separate from the local checkpoint.
2. Replace the example path below and pass `--merge-progress` once. The optional `--first` prioritizes an OE after interrupted work.
3. Omit `--merge-progress` on subsequent runs. Local results are retained. Older checkpoints cannot verify which articles belong to each search.

```powershell
python data-collection/Arnott/main.py --headless --merge-progress 'other-machine/.arnott-progress.json' --first 4H0616013A
```

If Python cannot verify the TecAlliance photo server certificate on Windows, run this in the same PowerShell session before retrying the collector.

```powershell
$env:SSL_CERT_FILE = python -m certifi
```

## Restore and convert photos

### Recover missing images

Preview missing files for AIC, Arnott, FEBI, Miessler, and SACHS.

```powershell
python data-collection/backfill_images.py --dry-run
```

To apply the changes, run the command without `--dry-run`.

```powershell
python data-collection/backfill_images.py
```

The script uses saved URLs and embedded Miessler HTML photos. It removes AIC placeholder URLs from old article JSON and updates saved OEM photo fields where applicable. Captures without a photo source need new supplier evidence.

Limit the run with supplier names, for example `python data-collection/backfill_images.py aic febi`. For a custom directory, specify one supplier and `--output PATH`.

### Convert older images to WebP

New downloads use WebP at quality 82 with a maximum edge of 760 pixels.

**Stop the collectors first.** Conversion updates article and OEM JSON paths and **deletes the replaced image files**. Use `--output PATH` for a custom capture directory.

```powershell
python data-collection/compact_images.py
```

## Record evidence

### Import observations from Autopoisk or public sources

Use the [visual parser](tecdoc-pilot/README.md) to collect TecDoc pages in Autopoisk. Map the results to GS articles and claim fields before import.

Save **one observation per line** in a UTF-8 file named `observations.jsonl`. Replace the sample values with actual evidence.

```json
{"gs_code":"SHS2003","kind":"oe","label":"Audi","value":"4F0616039S","relationship":"unspecified","source":{"origin":"Autopoisk OE catalog","location":"path/to/capture.jpeg"},"locator":"Diagram position and row","qualifiers":{"axle":"front","side":"left"}}
```

| Field | What to record |
| --- | --- |
| `kind` | `oe`, `aftermarket`, `identifier`, `application`, `technical`, or `oe_text` for an OE field that still needs parsing |
| `label` | Original or aftermarket brand when known for a cross-reference |
| `source.location` | Local capture, workbook path, or public URL |
| `locator` | Tab, diagram position, row, or cell |
| `qualifiers` | Restrictions such as chassis, production dates, suspension option, axle, or side |
| `raw` | Optional original text or structured row |

```powershell
python catalog/catalog.py import-evidence observations.jsonl
```

### Review a claim

For OE verification, check a manufacturer catalogue diagram or VIN-specific lookup in Autopoisk. Record the reviewed number and an explicit relationship such as `direct_replacement`, `fits_assembly`, or `search_alias`. The sample above uses `unspecified` and cannot be confirmed as written.

Replace `123` with the claim ID shown in the app. Supply your name and what you checked. SQLite retains every decision, including `confirmed`, `needs_review`, and `rejected`.

```powershell
python catalog/catalog.py review 123 confirmed --reviewer "Reviewer name" --note "Record the evidence and exact applicability checked"
```

## Run tests

Run all catalogue tests, including collection and web tests.

```powershell
python -B -m unittest discover -s catalog
```

For the web tests alone, use the filename filter.

```powershell
python -B -m unittest discover -s catalog -p test_web.py
```
