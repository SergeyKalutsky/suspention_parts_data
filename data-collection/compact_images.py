"""Convert saved supplier photos to WebP and update their capture metadata."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from collection_run import COLLECTION_OUTPUTS, PHOTO_EXTENSIONS, has_content, webp_bytes, write_atomic, write_json


def convert_photo(pair):
    source, target = pair
    data = webp_bytes(source)
    if target.exists():
        if target.read_bytes() != data:
            raise ValueError(f"{target} already exists with different content")
    else:
        write_atomic(target, data)
    return len(data)


def rewrite_paths(value, replacements):
    if isinstance(value, dict):
        path = value.get("path")
        if isinstance(path, str) and path in replacements:
            value["path"] = replacements[path]
            return 1
        return sum(rewrite_paths(item, replacements) for item in value.values())
    if isinstance(value, list):
        return sum(rewrite_paths(item, replacements) for item in value)
    return 0


def compact(root):
    photos = {
        path: path.with_suffix(".webp")
        for path in sorted((root / "images").rglob("*"))
        if path.is_file() and path.suffix.lower() in PHOTO_EXTENSIONS - {".webp"}
    }
    if not photos:
        return 0, 0, 0, 0
    if len(set(photos.values())) != len(photos):
        raise ValueError(f"Multiple photos map to the same WebP filename under {root}")
    replacements = {
        source.relative_to(root).as_posix(): target.relative_to(root).as_posix()
        for source, target in photos.items()
    }
    paths = sorted((root / "pages").rglob("*.json"))
    paths.extend(sorted(root.glob("oem-*.json")))
    paths.extend(sorted((root / "results").glob("oem-*.json")))
    updates = {}
    for path in paths:
        capture = json.loads(path.read_bytes())
        if rewrite_paths(capture, replacements):
            updates[path] = capture

    original_size = sum(path.stat().st_size for path in photos)
    with ThreadPoolExecutor(max_workers=8) as pool:
        webp_size = sum(pool.map(convert_photo, photos.items()))
    if not all(has_content(path) for path in photos.values()):
        raise OSError(f"Some WebP files were not written under {root}")
    for path, capture in updates.items():
        write_json(path, capture)
    for original in photos:
        original.unlink()
    return len(photos), original_size, webp_size, len(updates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="compact one custom capture root")
    args = parser.parse_args()
    if args.output is not None and not (args.output / "images").is_dir():
        parser.error("--output must contain an images directory")
    outputs = {"custom capture": args.output} if args.output is not None else COLLECTION_OUTPUTS
    for name, root in outputs.items():
        try:
            count, original, webp, updates = compact(root)
        except (OSError, ValueError) as error:
            parser.exit(1, f"{root}: {error}\n")
        print(f"{name}: {count} converted, {original / 1e6:.2f} MB to {webp / 1e6:.2f} MB, "
              f"{updates} capture records updated", flush=True)


if __name__ == "__main__":
    main()
