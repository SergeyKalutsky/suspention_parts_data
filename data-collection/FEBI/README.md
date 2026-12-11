# FEBI catalogue parser

Run from the project directory with Python and Chrome installed.

```powershell
python -m pip install -r 'data-collection/Air suspension specialists/FEBI/requirements.txt'
python 'data-collection/Air suspension specialists/FEBI/main.py'
```

By default the parser reads the adjacent `oems.txt`, seeded from GS articles without aftermarket references. Pass another UTF-8 text file with one OE number per line to change the queue. Blank lines and repeats are skipped. Numbers may contain spaces.

```powershell
python 'data-collection/Air suspension specialists/FEBI/main.py' --oems 'data-collection/Air suspension specialists/Arnott/oems.txt'
```

Each completed lookup writes `results/oem-<number>.json` beside the script. Use `--output` to choose another directory. Results include the input number, search URL, and FEBI matches from the partsfinder passenger-car catalogue. The article data includes the description, specifications, comparison numbers, displayed vehicle models and variants, image links, and source URL. The catalogue can return related numbers with kit suffixes. Review the article's comparison numbers before treating a search hit as a direct replacement.

Rerunning skips completed files, including confirmed empty results. A failed lookup remains pending for the next run. Use a new output directory to refresh the entire list.
