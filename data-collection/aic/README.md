# AIC Germany catalogue parser

From the project directory, install the dependencies and pass one or more AIC or OE numbers. Keep numbers with spaces quoted.

```powershell
python -m pip install -r data-collection/aic/requirements.txt
python data-collection/aic/main.py 71211 "221 320 4913" --limit 5 > aic-parts.jsonl
```

Each article is saved as JSON and source HTML under `data-collection/aic/pages`, with downloaded photos under `data-collection/aic/images`. The JSON includes the article number, product name, detail URL, technical specifications, OE references, vehicle applications, and photo URLs and local paths. Use `--output` to choose a different parent directory for these files and the run diagnostics.

The parser also streams one UTF-8 JSON line per product URL to stdout. PowerShell 7 can redirect that stream as shown above. The limit applies per lookup. AIC can return several products for one OE number. The parser checks each detail page against the article number in the search result and continues collecting other articles after a detail or photo failure.

The adjacent `oems.txt` is seeded from GS articles without aftermarket references. Pass it with `--oems`, or supply a different UTF-8 file with one OEM number per line. Blank lines and repeated numbers are skipped.

```powershell
python data-collection/aic/main.py --oems data-collection/aic/oems.txt > aic-parts.jsonl
```

On a rerun, AIC searches the supplied numbers again and reuses complete local article captures. The run report under `results/diagnostics` identifies failed lookups, including lookups with some articles saved. Rerunning those numbers can fill in missing articles or photos.

To parse a product detail page offline, supply the HTML file and its original detail URL. This saves the article and keeps the photo URLs for later collection.

```powershell
python data-collection/aic/main.py --html product.html --source-url "https://www.aic-germany.de/en/product-catalogue/8063"
```

Use the exported OE references and applications as reported AIC evidence. To import them into the GS catalogue, first map the AIC article to a GS code and convert the relevant rows to the evidence format documented in the [project README](../../README.md).
