# Open the suspension parts bundle on another Windows machine

## Extract the ZIP

Copy `gs-suspension-parts-2026-12-12.zip` to the work machine. Open PowerShell in the folder containing the ZIP and run the following commands. You can also use **Extract All** in File Explorer.

```powershell
Expand-Archive -LiteralPath .\gs-suspension-parts-2026-12-12.zip -DestinationPath .\gs-transfer
Set-Location .\gs-transfer\suspention_parts_data
```

## Open photos for factory article matching

Open the image folders in File Explorer. Article captures store paths relative to their supplier output folder. Keep each `images` directory beside its `pages` directory so those links keep working.

| Supplier | Photo folder |
| --- | --- |
| AIC | `data-collection/aic/images` |
| Arnott | `data-collection/arnott/images` |
| FEBI | `data-collection/FEBI/results/images` |
| Miessler | `data-collection/Miessler Automotive/images` |

AIC and Arnott filenames or subfolders include the supplier article number. For FEBI and Miessler, find the supplier article JSON in the corresponding `pages` folder, then read its `images` or `image` entry for the filename.

## Check the captures or resume collection

Use Python 3.11 or newer. Install Chrome if you plan to run a browser-based supplier collector.

```powershell
python -m pip install selenium beautifulsoup4 requests Pillow
python -B data-collection/backfill_images.py --dry-run
```

See [README.md](README.md) for collection commands. SACHS needs a retry when the ZF catalog responds. Its default queue contains 208 strut OE numbers.

The local catalog UI requires the existing `data/catalog.sqlite3`, or the factory and supplier workbooks under `data/source` to build it. Bring those files from the catalog machine if you need the UI. You can browse the extracted supplier photos and captures directly.
