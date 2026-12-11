# SACHS catalogue parser

The parser follows the FEBI batch workflow with Chrome and the [ZF Aftermarket catalogue](https://aftermarket.zf.com/en/catalog/). It searches the German catalogue market by default. Use `--country` to select another two-letter market code.

The adjacent `oems.txt` is seeded from GS struts without aftermarket references. Use `--oems` to point to a different UTF-8 text file with one OE number per line. Blank lines, comments starting with `#`, and duplicate numbers are skipped.

```powershell
python -m pip install -r 'data-collection/Air suspension specialists/SACHS/requirements.txt'
python 'data-collection/Air suspension specialists/SACHS/main.py'
```

By default, each completed lookup writes `results/oem-<number>.json` beside the script. Use `--output` to choose another folder. Results include the input and search URL, SACHS article numbers and product URLs, and any OE reference rows, specifications, vehicle rows, and image links exposed by the product page.

An article with `exact_oe_reference: true` contains the exact input number in the parsed OE reference section after normalization. A lookup with SACHS results and no exact OE reference is marked `review`. If the parser sees an unfamiliar result page or cannot identify a product's brand, the lookup stays pending. Completed results are skipped on subsequent runs for the same market. Use a fresh output directory to refresh the list.
