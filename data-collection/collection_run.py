"""Progress and diagnostics shared by supplier collectors."""

import json
import logging
import sys
from collections import Counter
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from time import monotonic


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
            temporary = self.report_path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(self.report_path)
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
