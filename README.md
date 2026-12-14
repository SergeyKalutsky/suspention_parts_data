# GS suspension parts catalog

The Flask catalogue runs locally through Waitress and saves edits and review decisions in [data/catalog.sqlite3](data/catalog.sqlite3). Install the dependencies once, then start the app from the project directory.

```powershell
python -m pip install -r catalog/requirements.txt
python catalog/catalog.py serve
```

Open [the catalogue](http://127.0.0.1:8765/). Press **/** to search by GS, supplier code, OE or aftermarket number, vehicle or chassis. Use **←** and **→** to move through filtered articles while keeping the selected tab. Expand a source to inspect its evidence. Voltage only means all active aftermarket records come from the Voltage catalogue, which can include several brands. Cross counts include unconfirmed candidates.

Press Ctrl+C to stop the server. Use `serve --port 8766` if port 8765 is in use. HTMX 2.0.8 and Alpine CSP 3.15.8 are served from `catalog/static`. No frontend build is required. Run the web tests with `python -B -m unittest discover -s catalog -p test_web.py`.

## Compare and review

In the Aftermarket tab, use the check mark or cross to approve or reject an active link with an optional note. Reopen a decision to review it again. Earlier notes stay in the review history. Table decisions leave OE numbers unchanged.

GS technical fields, OE numbers, photos and applications start with the factory order, YOUKEY and Linyi Tianyi. Use Add or Edit in the relevant tab to save a GS value. Edits supersede the displayed observation while preserving original evidence.

Open an aftermarket article number to compare the two parts. Select the OE references to bring across. The match approves the aftermarket link only. Direct supplier OE references start selected. Shared Voltage references require selection. Miessler utility numbers support matching only. The comparison keeps supplier spellings and prefers a formatted version when several spellings share a key. It ignores case and separators when checking for existing GS OEs, including rejected ones, within compatible makes. Each new OE needs its own decision in the OE tab. Existing decisions remain intact. Reopen an OE to review it again. The local app records the server account as reviewer.

## Compressor assemblies

Run `python catalog/assemblies.py` after imports to refresh candidate links. The [assemblies view](http://127.0.0.1:8765/assemblies) shows compressor and valve block pairs, decisions and unlinked valve blocks. Candidate evidence includes component listings, shared OE numbers and indirect references from aftermarket articles. Review factory applications and the listed variants before confirming.

On either article's Assemblies tab, select only the shared numbers that identify the complete compressor. Confirming a link shows those references on the parent and routes valve searches through that parent. The source claims remain unchanged. Other numbers retain their prior treatment. Reopening the link restores the original display. Re-running discovery preserves review history.

## Import source workbooks

The same requirements file includes the workbook importer dependencies.

```powershell
python -m pip install -r catalog/requirements.txt
python catalog/catalog.py seed
```

The factory order's `Общий` sheet supplies the GS articles. Catalog rows are joined by supplier and exact code after case, width, and whitespace normalization. Imports retain the workbook, sheet, cell and revision hash. Replaying the same files deduplicates evidence. Changed source files append observations, so conflicting revisions remain available for review. Back up the database before importing a new order revision. The rubber-sleeve quotation is registered as a component source and requires an explicit mapping to a GS article before its references can be attached.

The four data tables are `tech_info`, `original_cross_reference`, `aftermarket_cross_reference`, and `application`. Cross-reference brands can be blank. Claim IDs link each row to its evidence and reviews. On an existing catalog, `python catalog/catalog.py structure` upgrades the tables in place and attaches photos from matching .xlsx workbook rows. Pictures that span rows are skipped to avoid attaching a picture to the wrong product. Legacy .xls text is included through the workbook importer. Run `python catalog/legacy_photos.py` to attach single-cell YOUKEY compressor and air spring photos with matching supplier codes and OE rows.

## Add evidence from Autopoisk or public sources

To load the parsed Voltage captures and local photos from `data-collection/voltage/csv`, run `python catalog/catalog.py import-voltage`. This joins by the order's Voltage code, records the capture and CSV record behind each observation, and deduplicates an unchanged import. Voltage crosses are reported candidates. Photos from cross-reference listings carry their brand and article number.

Run `python catalog/catalog.py import-specialists` to import the saved Arnott and Bilstein JSON captures. Add `--dry-run` to preview the matches. The import joins existing GS OE numbers to the captured OE reference tables, checks part type and any known axle or side, and saves the aftermarket numbers as candidates with source-scoped specifications, vehicle rows, and available local photos. The source record retains the complete supplier OE reference table and identifies which references supported the GS match.

Use the [AIC Germany parser](data-collection/aic/README.md) to look up AIC or OE numbers and export product specifications, references, and applications for review.

Use the [FEBI parser](data-collection/FEBI/README.md) to look up OEM numbers from a text file and save one result per number.

Use the [SACHS parser](data-collection/SACHS/README.md) for OEM number lookups in the ZF Aftermarket catalogue.

For a transfer manifest, run `python catalog/import_collection.py MANIFEST.csv CONFLICT_DIRECTORY --gs-code AVB0002 --dry-run` to preview one article. Remove `--dry-run` to save candidates. Miessler imports accept both older individual pages and current per-OE results. Utility numbers support candidate matching only.

### OEM queues for a collection run

Run `python catalog/catalog.py queues` to rebuild the six `oems.txt` files from all eligible GS OEs, including every alternative on articles that already have crosses. Existing eligible numbers keep their order. SACHS covers struts. Bilstein covers struts, air springs and compressors. Arnott, Miessler, AIC and FEBI cover all four part types.

Run `python catalog/catalog.py rematch` after copying captures to the project. This indexes local supplier records, including unlinked products, and checks all compatible GS articles. The command also uses the existing database evidence and imported Voltage listings. Repeat runs preserve decisions and avoid duplicate links. No supplier website is queried.

Only active OE numbers recorded by YOUKEY, Linyi Tianyi or the factory order can establish aftermarket matches. The blue Factory badge identifies their origin even after rejection or a brand or formatting edit. A different number needs its own factory evidence. Approved aftermarket OEs and manual additions cannot create further matches on their own. Confirmed assembly routing transfers supplier references to the parent. Type, position and make restrictions still apply.

The OE Source column shows the original import and other articles listing the same number. Follow an article link to see its supporting factory OE. Shared Voltage listings and Miessler utility references are identified separately.

Former numbers appear in red. When the last supporting number goes away, the row becomes archived and drops out of active counts, search and approval. Restoring a supporting number reactivates the same claim with its review history. Direct order-code listings that never had an OE overlap retain their independent source and are labeled separately.

On the collection machine, install Chrome and the Python dependencies, then run the desired collectors from the project directory in PowerShell. Use PowerShell 7 for the AIC JSONL redirection.
If you copy an individual supplier folder, include `data-collection/collection_run.py` in its parent directory.

```powershell
python -m pip install selenium beautifulsoup4 requests Pillow
python data-collection/Arnott/main.py
python data-collection/Bilstein/main.py
python 'data-collection/Miessler Automotive/main.py' --headless
python data-collection/FEBI/main.py
python data-collection/SACHS/main.py
python data-collection/aic/main.py --oems data-collection/aic/oems.txt > aic-parts.jsonl
```

Miessler reads the `oems.txt` beside its script by default. Pass `--oems FILE` for another queue or repeat `--oem NUMBER` for individual lookups.

Git excludes collection outputs. Copy the supplier folders listed below back to the catalogue machine after collection.

| Supplier | Files and folders |
| --- | --- |
| Arnott | `pages`, `images`, and `.arnott-progress.json` |
| AIC | `pages`, `images`, and the JSONL file if redirected |
| Bilstein and Miessler | `results`, `pages`, and `images` |
| FEBI and SACHS | `results`, including its article captures and photos |
| Voltage | `pages` and the exported `csv` folder |

Arnott searches unchecked OE numbers even when a saved article already references them. Voltage uses the distributor's article numbers from `data-collection/voltage/articles.txt` and reuses saved pages that match those numbers.

To resume Arnott from two machines, copy the other machine's pages and images first. Older checkpoints cannot verify which articles belong to each search. Keep the other checkpoint separate and pass its path once with `--merge-progress`. The collector keeps local results and retries interrupted work before the optional priority OE.

```powershell
python data-collection/Arnott/main.py --headless --merge-progress data/weekend-2026-12-12/data-collection/arnott/.arnott-progress.json --first 4H0616013A
```

For subsequent runs, omit `--merge-progress`. If Python cannot verify the TecAlliance photo server's certificate on Windows, set `$env:SSL_CERT_FILE = python -m certifi` in the same PowerShell session before running the collector.

The collectors print live counts and an estimated time remaining to stderr. Each run prints the path to its timestamped JSON report in `results/diagnostics` or the `diagnostics` folder under a custom output directory. That folder also holds `collection.log` and, for browser failures, the latest saved HTML and screenshot.

Use the report's `results` for a second pass. Retry `failed` and `unconfirmed` entries first, along with any `interrupted` or `not_attempted` work. Inspect `review` entries for candidate matches. A `no_match` outcome means the supplier lookup completed without finding a matching product. Each run has its own report, so resumed runs preserve earlier findings.

### Restore product photos from saved captures

```powershell
python data-collection/backfill_images.py --dry-run
python data-collection/backfill_images.py
```

The script checks AIC, Arnott, FEBI, Miessler and SACHS captures for missing files. It uses saved photo URLs and can recover embedded Miessler photos from saved HTML. It also removes AIC's placeholder URL from old article JSON and updates photo fields in saved OEM results where applicable. A capture without a photo source needs new supplier evidence before a photo can be added.

Pass one or more supplier names to limit the run, for example `python data-collection/backfill_images.py aic febi`. For a custom capture directory, use a single supplier with `--output PATH`.

New product photo downloads use WebP at quality 82 with a maximum edge of 760 pixels. For older saved photos, run `python data-collection/compact_images.py` with the collectors stopped. It converts the photos, updates the article and OEM JSON paths, and removes the replaced image files. Pass `--output PATH` to convert a custom capture directory.

Import a UTF-8 JSON Lines file with one observation per line:

```powershell
python catalog/catalog.py import-evidence observations.jsonl
```

An illustrative OE observation:

```json
{"gs_code":"SHS2003","kind":"oe","label":"Audi","value":"4F0616039S","relationship":"unspecified","source":{"origin":"Autopoisk OE catalog","location":"path/to/capture.jpeg"},"locator":"Diagram position and row","qualifiers":{"axle":"front","side":"left"}}
```

Populate the example fields with actual evidence. Use `label` for the original or aftermarket brand when known. Other kinds are `identifier`, `oe_text` (an OE field requiring parsing), `application`, and `technical`. Use `qualifiers` for restrictions such as chassis, production dates, suspension option, axle, and side. Preserve the observed text or structured row in optional `raw`. Source location can be a local capture, workbook path, or public URL. Use `locator` for the relevant tab, diagram position, row, or cell.

Use the [visual parser](tecdoc-pilot/README.md) to collect TecDoc pages in Autopoisk. Map its output to GS article and claim fields before import. For OE verification, use a manufacturer catalog diagram or VIN-specific lookup from Autopoisk. Attach that evidence to a claim with an explicit relationship such as `direct_replacement`, `fits_assembly`, or `search_alias`. Record the result using the claim ID shown in the web view:

```powershell
python catalog/catalog.py review 123 confirmed --reviewer "Reviewer name" --note "Record the evidence and exact applicability checked"
```

The number 123 is an example. Other review decisions are `needs_review` and `rejected`. Each decision is recorded in SQLite history. Workbook imports start as reported evidence and make no replacement or fitment confirmations.
