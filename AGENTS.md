# GS suspension parts catalogue

We maintain the GS articles in `data/catalog.sqlite3`. For each article, establish what the part is, which original equipment (OE) numbers identify it, which aftermarket parts replace it and which assemblies it can fit. Review these decisions independently.

When the user requests changes to the catalogue site, check whether its local server is running. If it is live, restart it after testing with the same configuration and verify the updated site responds. Leave a stopped server stopped unless asked to start it.

## How to recheck a catalogue decision

Treat a request to check or recheck as read-only unless the user also asks for edits. A saved decision or **Checked** flag records prior work. Verify it against the evidence.

**Always show the evidence for each catalogue decision.** Cite a source beside each reference, including proposed additions and rejections. Give a direct link, diagram and callout, or workbook sheet and cell, and state what it establishes for that exact number and suffix. Distinguish a documented OE supersession from an aftermarket interchange. If the evidence is incomplete or conflicting, leave the decision pending and name the missing check.

1. **Read the current record.** Run the article summary, then inspect `--full` for the original supplier rows, photos where available, notes and review history. Look up the OEs together and inspect the assembly report. Read the other article in each relevant pair.
2. **Identify the exact part.** Compare the supplier order code, description and photo with the manufacturer's parts list and numbered diagram. If the gallery looks different, trace the callout and check whether it shows a sensor, fitting or other separately listed part. Explain any remaining discrepancy.
3. **Verify each cross.** Check the exact number, suffix, part type, position and relevant vehicle options or chassis breaks. Prefer the vehicle manufacturer's parts catalogue and the part maker's technical data. Trace repeated listings back to their source. A shared OE or vehicle model is a lead. Check each aftermarket variant before endorsing it.
4. **Test assembly fit.** Ask whether the component **can be part of** the proposed assembly in a documented configuration. It may be sold separately. Verify how the parts connect using the diagram, connecting line, mounting hardware or installation instructions. Check relevant differences such as port count, fittings and electrical connectors. Distinguish a hose connection from direct mounting. Do not extend one verified application to every vehicle using the pump.
5. **Report the outcome.** Give the recommendation first, then the saved status, exact codes, supporting links or workbook cells, and any limits or conflicting evidence. Say which decisions to keep, change or leave pending and why. If evidence is insufficient, identify the missing check. State what was actually changed.

### Display order in reports

List GS articles, OEs and aftermarket references in the order shown in the app. Preserve the app's tabs and sections, use one row per reference and put recommendations beside each row. Keep proposed additions separate. For a subset, preserve the relative order of the visible rows.

Check the current display order before reporting, especially after review changes. For article details, use the same read-only projection as the site in `catalog/web.py` (`workflow.gs_only` with the relevant tab settings, then `web.article_view`). The research JSON can have a different order.

### Example – AVB0014 and ASC0033

For the [Mercedes W211 parts diagram, group 32/232](https://merc.com.ua/mercedes-benz/cat/originalniy-katalog/42b4218df0da5defea050673f44d72eb), option 489, position 40 is compressor A2113200304 (ASC0033). Position 160 is valve block A2113200158 (AVB0014). Position 170 explicitly connects them by air line A2113270245 or A2113271745 depending on chassis. Use the callouts from the diagram being reviewed, as numbering varies.

This supports confirming ASC0033 as a parent of AVB0014 for that application even though YOUKEY KH004 is sold as a basic compressor. Keep A2113200158 and 2113200158 on the valve as direct OEs. Confirming a pair alone does not turn a component OE into an assembly OE. Recheck the live record before reporting its saved status.

## Read-only catalogue research

Run from the project root with the dependencies in `catalog/requirements.txt`. These commands return JSON from one read-only SQLite snapshot. They do not start the site or refresh matches. To inspect a copy, put `--db data/copy.sqlite3` before the subcommand.

```powershell
python -B catalog/research.py article SHA2021
python -B catalog/research.py article SHA2021 --full
python -B catalog/research.py oe "4F0 616 005 E" 37126858811
python -B catalog/research.py oe --file numbers.txt
python -B catalog/research.py assemblies SHA2021
python -B catalog/research.py check
```

- Start with the article summary. Use `--full` for source claims, raw evidence, locators, claim reviews and quotation audit cells. Article reports expect a database previously initialized by the site.
- Batch OEs in one call. Use one number per UTF-8 line. Matching ignores case and separators and preserves suffixes, input order, duplicates and misses. `claims` includes history. Check both `in_gs` and `status`. `match_codes` comes from the supplier matching index and can include components. `routes` shows confirmed parent assignments.
- For assemblies, compare fresh `current` evidence with saved pair `status` and individually `linked` numbers. A null status means no visible saved pair. Shared numbers alone do not establish fit. `python catalog/assemblies.py` **writes** changes.
- Run `check` before and after changes. It checks foreign keys, quotation contamination and linked/unlinked OE placement in the GS projection. Exit 1 means findings, 2 means a usage or database error. Unlinked counts alone are normal. This does not verify physical fit or an exported file.
- For custom queries, join `article.code` to `catalog_claim.gs_code` (latest review), then `catalog_claim.id` to `evidence.claim_id` and `evidence.source_id` to `source.id`. Use `workflow.gs_ids` for GS membership and `assemblies.routes` for routing. See README for existing import, review and rematch commands. Run `python -B -m unittest discover -s catalog` after code changes.

## Assembly matching and export

- Exclude OE evidence only from `GS repair kits Quotation 0904.XLSX`. Its kits exclude the air spring, dust cover and clamp. Keep its OE cells for audit only and preserve the same numbers when supported independently.
- In Linyi Tianyi's catalogue, “repair kit” on an Air Spring row means the spring itself. Import and match its OE references normally. Never exclude an OE based on the words “repair kit” alone.
- Evaluate each cross-reference separately. For compressors, apply the replacement rules below first. If a reference identifies a complete assembly that contains the component, classify it as an assembly reference. Link it to the parent article when exactly one existing assembly is a confirmed match.
- Keep the reference in **Unlinked** on the component if the parent is missing, multiple assemblies are possible, or the fit is uncertain. Do not reject a reference solely because its parent is unresolved.
- When the correct parent becomes available and the match is clear, move the reference from **Unlinked** to **Assembly** under that parent.
- On export, include linked assembly cross-references only on the main (parent) article. Omit them from the component (part-of article). Keep unlinked references on the component in the export. Preserve the underlying source evidence and review history.

### Compressor replacement rules

Base the classification on what customers can order to repair the vehicle. Use the OE diagram to verify fit and identify which parts the customer can reuse.

- Keep an air supply module OE **directly on the compressor** when the GS pump is a verified replacement for that application. A reusable cover, bracket, insulation or other mounting hardware included with the OE module does not by itself warrant an assembly reference.
- Use **Assembly** for a distinct, separately orderable replacement product, such as a compressor and valve block sold together. Verify the supplier order code and contents before routing a reference to that product. A shared callout in the OE diagram alone is insufficient.
- Record verified compressor and valve block compatibility even when the parts are sold separately. Keep the valve block's own OEs directly on the valve. Confirming the pair alone does not move either part's OEs or imply that the pump ships with the valve.
