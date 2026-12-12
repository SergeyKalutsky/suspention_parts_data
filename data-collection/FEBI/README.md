# FEBI catalogue parser

Run from the project directory with Python and Chrome installed.

```powershell
python -m pip install -r data-collection/FEBI/requirements.txt
python data-collection/FEBI/main.py
```

By default the parser reads the adjacent `oems.txt`, seeded from GS articles without aftermarket references. Pass another UTF-8 text file with one OE number per line to change the queue. Blank lines and repeats are skipped. Numbers may contain spaces.

```powershell
python data-collection/FEBI/main.py --oems data-collection/Arnott/oems.txt
```

Each completed lookup writes `results/oem-<number>.json` beside the script. Each article is also saved during collection as JSON and source HTML under `results/pages`, with downloaded photos under `results/images`. Use `--output` to choose another results directory. The captures include specifications, comparison numbers, displayed vehicle models and variants, photo URLs and local paths, and the source URL. The catalogue can return related numbers with kit suffixes. Review the article's comparison numbers before treating a search hit as a direct replacement.

Rerunning skips confirmed empty results and lookups with complete captures. It backfills missing captures for older OEM result files and reuses saved articles when retrying a failed lookup or missing photo. Use a new output directory to collect the entire list again.
