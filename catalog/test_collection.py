import csv
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from import_collection import TYPES, captures, prepare, utility_matches


class CollectionTests(unittest.TestCase):
    def test_arnott_valve_headers(self):
        for header in ("Arnott", "Arnott Original OES-Product"):
            item = {"description": header + "\nValve, compressed air system\nFound via OE number (4F0616013)"}
            self.assertEqual(TYPES[prepare("Arnott", item).lower()], "AVB")
        self.assertEqual(prepare("Arnott", {"description": "Other\nValve, compressed air system"}), "")

    def test_miessler_pages_and_batched_results(self):
        item = {"article": "5365-01-6013", "utility_numbers": ["4F0-616-013"]}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = root / "manifest.csv"
            with manifest.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["File", "Status", "SHA256"])
                for name, record in [("pages/a", item), ("results/b", {"articles": [item, item]}),
                                     ("results/c", {"articles": []})]:
                    rel = Path("data-collection/Miessler Automotive") / (name + ".json")
                    (root / rel.parent).mkdir(parents=True, exist_ok=True)
                    data = json.dumps(record).encode()
                    (root / rel).write_bytes(data)
                    writer.writerow([rel, "Conflict", sha256(data).hexdigest()])
            rows = list(captures(manifest, root))
            self.assertEqual([(b, a) for b, _, _, a in rows], [("Miessler Automotive", item)] * 3)
            index = {"4f0616013": {"AVB0002": {"vag"}, "ASC0001": {"vag"}}}
            self.assertEqual(set(utility_matches(rows[1][-1], "AVB", "", index, {})), {"AVB0002"})
