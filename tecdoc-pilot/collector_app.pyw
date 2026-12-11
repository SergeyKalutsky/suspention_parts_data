"""Desktop front end for collecting the TecDoc tab open in Autopoisk."""

import ctypes
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
from pathlib import Path
import re
import tkinter as tk
from tkinter import ttk
from uuid import uuid4

from open_screen import READERS, export_rows, merge_pages
from parse import read_frames
from rdp_capture import capture


EXPORTS = Path(__file__).resolve().parent / "exports"
LABELS = {
    "technical": "Technical details",
    "oe": "OE references",
    "fitment": "Applications",
    "analogues": "Aftermarket analogues",
}


class Collection:
    def __init__(self, brand, article):
        self.brand, self.article = brand, article
        label = re.sub(r'[^\w.-]+', '_', f'{brand}_{article}').strip('._')[:70] or "TecDoc"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.directory = EXPORTS / f"{label}_{stamp}_{uuid4().hex[:6]}"
        self.pages = {}
        self.last_tab = None

    def collect(self, tab, bmp):
        captures = self.directory / "captures"
        captures.mkdir(parents=True, exist_ok=True)
        name = f"{tab}-{uuid4().hex[:10]}"
        source = name + ".bmp"
        (captures / source).write_bytes(bmp)
        frame = read_frames(captures, [name], tab)[name]
        page = [dict(row, source=source) for row in READERS[tab](frame)]
        if not page:
            raise ValueError(f"No readable {LABELS[tab].lower()} rows. Check the visible tab and layout.")
        stored = self.pages.get(tab, [])
        if tab == "technical" or not stored:
            merged = page
        else:
            try:
                # The stored list contains the stitched rows, so OCR runs only on the new frame.
                merged = merge_pages(tab, [stored, page])
            except ValueError as error:
                raise ValueError("No clear overlap. Scroll back until two complete rows repeat, then collect again.") from error
        export_rows(tab, merged, self.directory / tab, article=self.article, brand=self.brand,
                    capture_dir=captures)
        self.pages[tab] = merged
        self.last_tab = tab
        return len(merged), sum(row["needs_review"] for row in merged)


class Collector:
    def __init__(self, root):
        self.root = root
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.collection = None
        self.busy = False
        self.brand = tk.StringVar()
        self.article = tk.StringVar()
        self.status = tk.StringVar(value="Ready to collect a visible TecDoc tab.")
        self.enabled = {tab: tk.BooleanVar(value=True) for tab in LABELS}
        self.counts = {tab: tk.StringVar() for tab in LABELS}

        root.title("TecDoc Collector")
        root.minsize(460, 354)
        root.columnconfigure(0, weight=1)
        root.protocol("WM_DELETE_WINDOW", self.close)
        body = ttk.Frame(root, padding=18)
        body.grid(sticky="nsew")
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="TecDoc Collector", font=("Segoe UI", 16, "bold")).grid(
            row=0, columnspan=2, sticky="w", pady=(0, 12)
        )
        ttk.Label(body, text="Brand").grid(row=1, column=0, sticky="w", padx=(0, 12))
        brand_input = ttk.Entry(body, textvariable=self.brand)
        brand_input.grid(row=1, column=1, sticky="ew", pady=(0, 7))
        ttk.Label(body, text="Article").grid(row=2, column=0, sticky="w", padx=(0, 12))
        ttk.Entry(body, textvariable=self.article).grid(row=2, column=1, sticky="ew", pady=(0, 10))
        brand_input.focus_set()

        tabs = ttk.LabelFrame(body, text="Data to collect", padding=(9, 4))
        tabs.grid(row=3, columnspan=2, sticky="ew", pady=(0, 10))
        tabs.columnconfigure(1, weight=1)
        for index, (tab, label) in enumerate(LABELS.items()):
            ttk.Checkbutton(tabs, text=label, variable=self.enabled[tab]).grid(row=index, sticky="w")
            ttk.Label(tabs, textvariable=self.counts[tab]).grid(row=index, column=1, sticky="e")
        ttk.Label(body, text="Open the tab you want. Scroll manually to collect the next view.",
                  wraplength=415).grid(row=4, columnspan=2, sticky="w", pady=(0, 9))

        actions = ttk.Frame(body)
        actions.grid(row=5, columnspan=2, sticky="ew")
        self.collect_button = ttk.Button(actions, text="Collect", command=self.start)
        self.collect_button.pack(side="left")
        self.new_button = ttk.Button(actions, text="New collection", command=self.reset)
        self.new_button.pack(side="left", padx=8)
        ttk.Button(actions, text="Open exports", command=self.open_exports).pack(side="right")
        ttk.Label(body, textvariable=self.status, wraplength=415).grid(
            row=6, columnspan=2, sticky="w", pady=(12, 0)
        )

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.collect_button.configure(state=state)
        self.new_button.configure(state=state)

    def reset(self):
        self.collection = None
        for count in self.counts.values():
            count.set("")
        self.status.set("Ready for a new collection.")

    def start(self):
        selected = [tab for tab in LABELS if self.enabled[tab].get()]
        if not selected:
            self.status.set("Check at least one data type.")
            return
        brand, article = self.brand.get().strip(), self.article.get().strip()
        if not article:
            self.status.set("Paste or enter the article number to label the export.")
            return
        if not self.collection or (brand, article) != (self.collection.brand, self.collection.article):
            self.reset()
            self.collection = Collection(brand, article)
        self.set_busy(True)
        self.status.set("Capturing the Autopoisk window…")
        # Clear our own window from the screen before copying any pixels.
        self.root.withdraw()
        self.root.after(275, lambda: self.collect_frame(selected))

    def collect_frame(self, selected):
        try:
            bmp, tab = capture()
        except (ValueError, OSError) as error:
            self.root.deiconify()
            self.set_busy(False)
            self.status.set(str(error))
            return
        self.root.deiconify()
        # The Applications heading can scroll off-screen. Its prior capture identifies
        # the continuing list. One checked type also provides an explicit selection.
        if tab is None and self.collection.last_tab == "fitment" and "fitment" in selected:
            tab = "fitment"
        if tab is None and len(selected) == 1:
            tab = selected[0]
        if tab not in selected:
            self.set_busy(False)
            if tab in LABELS:
                self.status.set(f"{LABELS[tab]} is open. Check it or open one of the checked tabs.")
            else:
                self.status.set("Open a supported TecDoc tab. If its heading is off-screen, check only that data type.")
            return
        self.status.set(f"Reading {LABELS[tab].lower()}…")
        job = self.worker.submit(self.collection.collect, tab, bmp)
        self.finish(tab, job)

    def finish(self, tab, job):
        if not job.done():
            self.root.after(100, lambda: self.finish(tab, job))
            return
        self.set_busy(False)
        try:
            rows, review = job.result()
        except (ValueError, OSError, RuntimeError) as error:
            self.status.set(str(error))
            return
        self.counts[tab].set(f"{rows} rows · {review} to review")
        self.status.set(f"Saved {rows} rows to {tab}.csv and {tab}.json.")

    def open_exports(self):
        path = self.collection.directory if self.collection else EXPORTS
        if not path.exists():
            path = EXPORTS
        try:
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(path)
        except OSError as error:
            self.status.set(str(error))

    def close(self):
        if not self.busy:
            self.worker.shutdown(wait=False)
            self.root.destroy()


if __name__ == "__main__":
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    window = tk.Tk()
    Collector(window)
    window.mainloop()
