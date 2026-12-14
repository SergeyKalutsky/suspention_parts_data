# SACHS catalogue parser

The parser follows the FEBI batch workflow with Chrome and the [ZF Aftermarket catalogue](https://aftermarket.zf.com/en/catalog/). It searches the German catalogue market by default. Use `--country` to select another two-letter market code.

The adjacent `oems.txt` is seeded from all eligible GS strut OEs. Use `--oems` to point to a different UTF-8 text file with one OE number per line. Blank lines, comments starting with `#`, and duplicate numbers are skipped.

```powershell
python -m pip install -r data-collection/SACHS/requirements.txt
python data-collection/SACHS/main.py
```

Add `--visible` to run the same queue with headless mode off. For example,
`python data-collection/SACHS/main.py --visible` opens Chrome and resumes pending lookups.
For a single visible check, add `--oem C2D11675`. A timeout saves the last page
to `latest-timeout.html` in the output folder for diagnosis.

By default, each completed lookup writes `results/oem-<number>.json` beside the script. The collector saves each article's JSON and source HTML under `results/pages/<country>` as it goes and saves product photos under `results/images`. Use `--output` to choose another results folder. The captures include SACHS article numbers and product URLs, OE reference rows, specifications, vehicle rows, and available photos.

An article with `exact_oe_reference: true` contains the exact input number in the parsed OE reference section after normalization. A lookup with SACHS results and no exact OE reference is marked `review`. If a page or photo fails, the lookup stays pending and completed article captures remain available. Reruns skip complete lookups for the same market and backfill missing files. Use a fresh output directory to refresh the list.

To check one OE in a separate output folder, run:

```powershell
python data-collection/SACHS/main.py --oem C2D11675 --output data-collection/SACHS/results/test
```

Page-load timeouts and HTTP 408, 500, 502, 503 and 504 get two retries after 5 and 15 seconds. HTTP 401, 403 or 429 stops the batch immediately. Other failures stop the batch after five consecutive failed OE lookups. Failed lookups remain pending. A recognized result resets the failure count. Use Chrome with navigation response status support.

Run the offline tests with `python -B -m unittest discover -s data-collection/SACHS -p test_sachs.py`.
