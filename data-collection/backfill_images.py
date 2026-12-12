"""Audit and restore product photos from collected supplier captures."""

import argparse
import json
import sys
from collections import Counter
from importlib import import_module
from pathlib import Path

import requests

from aic import main as aic
from collection_run import ArticleStore, download_photo, has_content, write_json


ROOT = Path(__file__).resolve().parent
OUTPUTS = {
    "aic": ROOT / "aic",
    "arnott": ROOT / "Arnott",
    "febi": ROOT / "FEBI" / "results",
    "miessler": ROOT / "Miessler Automotive",
    "sachs": ROOT / "SACHS" / "results",
}
PHOTO_FIELDS = ("image_urls", "images", "image")


def read_record(path):
    record = json.loads(path.read_bytes())
    if not isinstance(record, dict):
        raise ValueError("Expected a JSON object")
    return record


def restore_aic(root, path, article, client, dry_run):
    urls = article["image_urls"]
    if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
        raise ValueError("Invalid AIC photo URLs")
    records = aic.image_records(path.stem, article)
    if not dry_run:
        errors = aic.save_product_photos(
            client, root, path.stem, article, lambda image, error: f"{image['url']} | {error}",
        )
        if errors:
            raise OSError(" / ".join(errors))
    if not records:
        return "no photo"
    complete = article.get("images") == records and all(aic.has_image(root, image) for image in records)
    return "complete" if complete else "pending"


def restore_arnott(root, path, article, dry_run):
    photo = article["images"]
    if photo is None:
        return "no photo"
    if photo.get("path") != f"images/{path.stem}.jpg" or not photo.get("url"):
        raise ValueError("Invalid Arnott photo record")
    if not dry_run:
        download_photo(root, photo["url"], relative=Path(photo["path"]))
    return "complete" if has_content(root / photo["path"]) else "pending"


def restore_shared(brand, root, path, article, market, dry_run):
    store = ArticleStore(root, market=market, distinguish_urls=brand in {"miessler", "sachs"})
    number, url = article["article"], article["source_url"]
    if store.path(number, url) != path:
        raise ValueError("Article identity does not match the capture filename")
    if "image_urls" in article:
        urls = article["image_urls"]
        if not isinstance(urls, list) or not all(isinstance(link, str) for link in urls):
            raise ValueError("Invalid product photo URLs")
        has_photo_source = bool(urls)
    else:
        has_photo_source = article["image"] is not None
    if store.photos_complete(article):
        return "complete" if has_photo_source else "no photo"
    if dry_run:
        return "pending"

    image = article.get("image")
    if brand == "miessler" and image and not image.get("url"):
        miessler = import_module("Miessler Automotive.main")
        try:
            recovered = miessler.parse_article(path.with_suffix(".html").read_bytes(), url, number, root)["image"]
        except miessler.CatalogError as error:
            raise ValueError(str(error)) from error
        if not store.has_photo(recovered):
            raise ValueError("Embedded photo missing from the saved HTML")
        article["image"] = recovered
        write_json(path, article)
    else:
        store.save_photos(article)
    return "complete" if has_photo_source else "no photo"


def sync_oem_results(brand, root, photos):
    directory = root / "results" if brand == "miessler" else root
    updated = errors = 0
    for path in sorted(directory.glob("oem-*.json")):
        try:
            result = read_record(path)
            changed = False
            for article in result.get("articles", []):
                market = result.get("country", "") if brand == "sachs" else ""
                key = (market, article.get("article"), article.get("source_url"))
                for field, value in photos.get(key, {}).items():
                    if article.get(field) != value:
                        article[field] = value
                        changed = True
            if changed:
                write_json(path, result)
                updated += 1
        except (OSError, ValueError, TypeError, AttributeError) as error:
            print(f"{path} | {error}", file=sys.stderr)
            errors += 1
    return updated, errors


def backfill(brand, root, client, dry_run):
    counts = Counter()
    photos = {}
    for path in sorted((root / "pages").rglob("*.json")):
        try:
            article = read_record(path)
            if brand == "aic":
                counts["placeholder URLs"] += sum(aic.is_placeholder(url) for url in article["image_urls"])
                status = restore_aic(root, path, article, client, dry_run)
            elif brand == "arnott":
                status = restore_arnott(root, path, article, dry_run)
            else:
                market = path.parent.name if brand == "sachs" and path.parent != root / "pages" else ""
                status = restore_shared(brand, root, path, article, market, dry_run)
                if not dry_run:
                    photos[market, article["article"], article["source_url"]] = {
                        field: article[field] for field in PHOTO_FIELDS if field in article
                    }
            counts[status] += 1
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"{path} | {error}", file=sys.stderr)
            counts["errors"] += 1
    total = sum(counts[status] for status in ("complete", "no photo", "pending", "errors"))
    print(
        f"{brand}: {total} captures, {counts['complete']} with photos, {counts['no photo']} without a photo source, "
        f"{counts['pending']} pending, {counts['errors']} errors",
        flush=True,
    )
    if counts["placeholder URLs"]:
        action = "would remove" if dry_run else "processed"
        print(f"  {action} {counts['placeholder URLs']} AIC placeholder references", flush=True)
    if photos:
        updated, errors = sync_oem_results(brand, root, photos)
        if updated:
            print(f"  updated {updated} saved OEM results", flush=True)
        counts["errors"] += errors
    return not counts["errors"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brands", nargs="*", metavar="BRAND", help="aic, arnott, febi, miessler, sachs (default: all)")
    parser.add_argument("--output", type=Path, help="custom capture output root for one brand")
    parser.add_argument("--dry-run", action="store_true", help="audit files without changing or downloading them")
    args = parser.parse_args()
    brands = dict.fromkeys(brand.lower() for brand in args.brands) if args.brands else OUTPUTS
    if unknown := brands.keys() - OUTPUTS.keys():
        parser.error(f"unknown brand(s): {', '.join(sorted(unknown))}")
    if args.output is not None and len(brands) != 1:
        parser.error("--output requires one brand")
    if args.output is not None and not args.output.is_dir():
        parser.error("--output must be an existing capture directory")

    with requests.Session() as session:
        client = aic.CatalogueClient(session)
        results = [backfill(brand, args.output or OUTPUTS[brand], client, args.dry_run) for brand in brands]
    return int(not all(results))


if __name__ == "__main__":
    raise SystemExit(main())
