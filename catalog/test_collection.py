import csv
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from import_collection import TYPES, captures, prepare, utility_matches


class CollectionTests(unittest.TestCase):
    def test_only_0904_quotation_excludes_oe_numbers(self):
        from contextlib import closing, nullcontext
        from unittest.mock import patch
        from catalog import CATALOGS, add_source, connect, import_supplier, initialize_schema
        from workflow import supplier_sources
        with closing(connect(":memory:")) as db:
            initialize_schema(db)
            db.execute("INSERT INTO article VALUES ('SHA2001','Air springs',1)")
            codes = {"SHA2001": {"YOUKEY":"X", "Linyi Tianyi":"Z"}}
            examples = [
                ("repair kits", "GS repair kits Quotation 0904.XLSX", ["X", "111111/222222", "Model"]),
                ("Linyi Tianyi", "Linyi Tianyi.xlsx",
                 [None, "Air Spring"] + [None]*5 + ["Z", "Front repair kit", "333333"]),
                ("Air Spring1", "YOUKEY Air Spring1.xls", [None, "X", "111111"]),
                ("repair kits", "Other repair kits.xlsx", ["X", "444444", "Model"]),
            ]
            for marker, filename, row in examples:
                spec = next(item for item in CATALOGS if item[0] == marker)
                sid = add_source(db, spec[1], filename)
                with patch("catalog.workbook_source", return_value=sid), patch(
                    "catalog.workbook_rows", return_value=nullcontext(("Sheet", [row]))
                ):
                    for _ in range(2):
                        import_supplier(db, Path(filename), spec, codes)
            sources = supplier_sources(db)
            self.assertEqual(set(sources), {("SHA2001", n) for n in ("111111", "333333", "444444")})
            self.assertEqual(len(sources["SHA2001", "111111"]), 1)
            self.assertEqual(db.execute("SELECT count(*) FROM repair_kit_cell").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM original_cross_reference").fetchone()[0], 3)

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
