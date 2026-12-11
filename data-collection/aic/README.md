# AIC Germany catalogue parser

From the project directory, install the dependencies and pass one or more AIC or OE numbers. Keep numbers with spaces quoted.

```powershell
python -m pip install -r data-collection/aic/requirements.txt
python data-collection/aic/main.py 71211 "221 320 4913" --limit 5 > aic-parts.jsonl
```

In PowerShell 7, the command writes UTF-8 JSON Lines. Each record includes the AIC article number, product name, detail URL, technical specifications, OE references, vehicle applications, and image links. The limit applies per lookup. AIC sometimes returns several matches for one OE number. The parser deduplicates results that share a product URL and checks each detail page against the article number in the search result.

The adjacent `oems.txt` is seeded from GS articles without aftermarket references. Pass it with `--oems`, or supply a different UTF-8 file with one OEM number per line. Blank lines and repeated numbers are skipped.

```powershell
python data-collection/aic/main.py --oems data-collection/aic/oems.txt > aic-parts.jsonl
```

To parse a product detail page you have already saved, supply the HTML file and its original detail URL.

```powershell
python data-collection/aic/main.py --html product.html --source-url "https://www.aic-germany.de/en/product-catalogue/8063"
```

Use the exported OE references and applications as reported AIC evidence. To import them into the GS catalogue, first map the AIC article to a GS code and convert the relevant rows to the evidence format documented in the [project README](../../README.md).
