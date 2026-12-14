"""Progress and diagnostics shared by supplier collectors."""

import json
import logging
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


PHOTO_EXTENSIONS = {".avif", ".bmp", ".gif", ".img", ".jpeg", ".jpg", ".png", ".webp"}
PHOTO_MAX_SIZE = 760
PHOTO_QUALITY = 82
COLLECTION_ROOT = Path(__file__).resolve().parent
COLLECTION_OUTPUTS = {
    "aic": COLLECTION_ROOT / "aic",
    "arnott": COLLECTION_ROOT / "Arnott",
    "febi": COLLECTION_ROOT / "FEBI" / "results",
    "miessler": COLLECTION_ROOT / "Miessler Automotive",
    "sachs": COLLECTION_ROOT / "SACHS" / "results",
}


def webp_bytes(source):
    from PIL import Image, ImageOps

    with Image.open(source) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode not in {"RGB", "RGBA"}:
            image = image.convert("RGBA" if "transparency" in image.info or "A" in image.getbands() else "RGB")
        image.thumbnail((PHOTO_MAX_SIZE, PHOTO_MAX_SIZE), Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, format="WEBP", quality=PHOTO_QUALITY, method=4)
        return output.getvalue()


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_json(path, data):
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    write_atomic(path, content.encode("utf-8"))


def has_content(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def download_photo(root, url, *, relative=None):
    source = urlsplit(url)
    if source.scheme not in {"https", "http"} or not source.netloc:
        raise ValueError(f"Invalid photo URL {url}")
    if relative is None:
        stem = sha256(url.encode()).hexdigest()[:24]
        relative = Path("images") / (stem + ".webp")
        if has_content(root / relative):
            return {"url": url, "path": relative.as_posix()}
        for path in (root / "images").glob(f"{stem}.*"):
            if path.suffix.lower() in PHOTO_EXTENSIONS and has_content(path):
                return {"url": url, "path": path.relative_to(root).as_posix()}
    elif has_content(root / relative):
        return {"url": url, "path": relative.as_posix()}
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=30) as response:
        content_type = response.headers.get_content_type()
        data = response.read()
    if not data or not content_type.startswith("image/"):
        raise ValueError(f"Unexpected photo response from {url}")
    if relative.suffix.lower() == ".webp":
        data = webp_bytes(BytesIO(data))
    write_atomic(root / relative, data)
    return {"url": url, "path": relative.as_posix()}


class ArticleStore:
    """Keep completed detail pages independently from their OEM lookups."""

    def __init__(self, root, *, market="", distinguish_urls=False):
        self.root = root
        self.pages = root / "pages" / market
        self.distinguish_urls = distinguish_urls

    def path(self, number, url):
        number = "".join(number.upper().split())
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,79}", number):
            number = "~" + sha256(number.encode()).hexdigest()[:24]
        if self.distinguish_urls:
            number += "-" + sha256(url.encode()).hexdigest()[:16]
        return self.pages / f"article-{number}.json"

    def read(self, number, url):
        path = self.path(number, url)
        try:
            article = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(article, dict) or article.get("source_url") != url:
            return None
        stored_number = article.get("article")
        if not isinstance(stored_number, str) or self.path(stored_number, url) != path:
            return None
        if "image_urls" in article and not isinstance(article["image_urls"], list):
            return None
        photo = article.get("image")
        if photo is not None and not isinstance(photo, dict):
            return None
        if not has_content(path.with_suffix(".html")):
            return None
        return article

    def save(self, article, html):
        path = self.path(article["article"], article["source_url"])
        write_atomic(path.with_suffix(".html"), html.encode("utf-8"))
        write_json(path, article)

    def has_photo(self, record):
        relative = record.get("path") if isinstance(record, dict) else None
        if not isinstance(relative, str):
            return False
        path = Path(relative)
        return (len(path.parts) == 2 and path.parts[0] == "images"
                and path.parts[1] not in {".", ".."} and has_content(self.root / path))

    def photos_complete(self, article):
        if "image_urls" in article:
            photos = article.get("images", [])
            return (isinstance(photos, list) and all(self.has_photo(photo) for photo in photos)
                    and [photo.get("url") for photo in photos] == article["image_urls"])
        photo = article.get("image")
        return photo is None or self.has_photo(photo)

    def complete(self, article):
        number, url = article.get("article"), article.get("source_url")
        if not isinstance(number, str) or not isinstance(url, str):
            return False
        stored = self.read(number, url)
        return stored is not None and self.photos_complete(stored) and self.photos_complete(article)

    def save_photos(self, article):
        if self.photos_complete(article):
            return
        try:
            if "image_urls" in article:
                article["images"] = []
                failures = []
                for url in article["image_urls"]:
                    try:
                        article["images"].append(download_photo(self.root, url))
                    except (OSError, ValueError) as error:
                        failures.append((url, error))
                if failures:
                    url, error = failures[0]
                    raise OSError(f"{len(failures)} photo download(s) failed. First failure at {url}: {error}") from error
            else:
                article["image"] = download_photo(self.root, article["image"]["url"])
        finally:
            write_json(self.path(article["article"], article["source_url"]), article)


def duration(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02}m"
    if minutes:
        return f"{minutes}m {seconds:02}s"
    return f"{seconds}s"


class CollectionRun:
    def __init__(self, directory, supplier, pending, *, skipped=0, duplicates=0, unit="OEM"):
        self.directory = directory / "diagnostics"
        self.supplier = supplier
        self.pending = list(pending)
        self.skipped = skipped
        self.duplicates = duplicates
        self.unit = unit
        self.logger = logging.getLogger(supplier.lower())
        self.results = []
        self.counts = Counter()
        self.current = None

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        self.started_at = datetime.now(timezone.utc)
        run_id = self.started_at.strftime("%Y%m%dT%H%M%S.%fZ")
        self.report_path = self.directory / f"run-{run_id}.json"
        self.handler = RotatingFileHandler(
            self.directory / "collection.log", maxBytes=5_000_000, backupCount=2, encoding="utf-8",
        )
        self.handler.setFormatter(logging.Formatter(f"%(asctime)s {run_id} %(levelname)s %(message)s"))
        self.logger.setLevel(logging.DEBUG)
        self.logger.addHandler(self.handler)
        self.started = monotonic()
        self.note(
            f"{self.supplier} | {len(self.pending)} {self.unit} lookups queued, "
            f"{self.skipped} already complete, {self.duplicates} duplicate entries skipped"
        )
        return self

    def __exit__(self, error_type, error, traceback):
        try:
            if error is not None:
                self.logger.error("Run stopped", exc_info=(error_type, error, traceback))
            if error is not None and self.current is not None:
                status = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
                self.record(status, detail=str(error) or error_type.__name__)
            elif not self.results:
                self.progress()
            payload = {
                "supplier": self.supplier,
                "started_at": self.started_at.isoformat(),
                "elapsed_seconds": round(monotonic() - self.started, 1),
                "skipped": self.skipped,
                "duplicates": self.duplicates,
                "run_error": f"{error_type.__name__} {error}".strip() if error is not None else "",
                "counts": dict(self.counts),
                "results": self.results,
                "not_attempted": self.pending[len(self.results):],
            }
            write_json(self.report_path, payload)
            self.note(f"Run report saved to {self.report_path}")
        finally:
            self.logger.removeHandler(self.handler)
            self.handler.close()

    def note(self, message):
        print(message, file=sys.stderr, flush=True)
        self.logger.info(message)

    def begin(self, query):
        self.current = query
        self.note(f"[{len(self.results) + 1}/{len(self.pending)}] {self.unit} {query}")

    def record(self, status, *, articles=0, articles_skipped=0, detail=""):
        self.results.append({
            "query": self.current, "status": status, "articles": articles,
            "articles_skipped": articles_skipped, "detail": detail,
        })
        self.counts[status] += 1
        self.counts["articles"] += articles
        self.counts["articles_skipped"] += articles_skipped
        outcome = status.replace("_", " ")
        self.note(f"  {self.current} | {outcome}, {articles} articles" + (f" | {detail}" if detail else ""))
        self.current = None
        self.progress()

    def progress(self):
        done = len(self.results)
        total = len(self.pending)
        remaining = total - done
        elapsed = monotonic() - self.started
        eta = "0s"
        if remaining:
            eta = duration(elapsed * remaining / done) if done else "estimating"
        counts = ", ".join(
            f"{self.counts[status]} {label}"
            for status, label in (
                ("matched", "matched"), ("no_match", "confirmed no match"), ("review", "for review"),
                ("failed", "failed"), ("unconfirmed", "unconfirmed"), ("interrupted", "interrupted"),
            )
        )
        self.note(
            f"{done}/{total} processed | {counts} | {self.counts['articles']} articles, "
            f"{self.counts['articles_skipped']} article skips, {self.counts['retries']} retries | "
            f"{self.skipped + self.duplicates} lookups skipped, {remaining} left, "
            f"elapsed {duration(elapsed)}, ETA {eta}"
        )

    def failure(self, error, *, browser=None, context="", retry=False):
        message = getattr(error, "msg", None) or str(error)
        first_line = message.strip().partition("\n")[0]
        detail = " ".join(filter(None, (type(error).__name__, context, first_line)))
        self.logger.exception("%s %s | %s", self.unit, self.current, detail)
        if browser is not None:
            self.capture_browser(browser)
        if retry:
            self.counts["retries"] += 1
            self.note(f"  {self.current} will retry | {detail}")
        return detail

    def capture_browser(self, browser):
        try:
            self.logger.error("Browser URL at failure %s", browser.current_url)
        except Exception:
            self.logger.warning("Could not read the browser URL", exc_info=True)
        try:
            (self.directory / "latest-failure.html").write_text(browser.page_source, encoding="utf-8")
        except Exception:
            self.logger.warning("Could not capture browser HTML", exc_info=True)
        try:
            if not browser.save_screenshot(str(self.directory / "latest-failure.png")):
                self.logger.warning("Could not save browser screenshot")
        except Exception:
            self.logger.warning("Could not capture browser screenshot", exc_info=True)
