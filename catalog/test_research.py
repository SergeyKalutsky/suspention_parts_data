from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import assemblies
import catalog
import research
import web
import workflow


class ResearchTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.db = db = catalog.connect(self.path)
        self.addCleanup(db.close)
        catalog.initialize_schema(db)
        web.create_app(self.path)
        db.executemany("INSERT INTO article VALUES (?, 'test', 1)",
                       [(c,) for c in ("SHA0001", "SHS0001", "SHS0002")])
        self.kit = catalog.add_source(db, "YOUKEY", "data/source/GS repair kits Quotation 0904.XLSX")
        catalog.keep_kit_cell(db, "SHA0001", self.kit, "A1", "AB123456")
        self.source = catalog.add_source(db, "Linyi Tianyi", "springs.xlsx")
        self.child = self.add("SHA0001")
        workflow.save_annotation(db, self.child, {"scope": "fits_assembly"})
        self.parent = self.add("SHS0001")
        db.commit()

    def add(self, code, source=None):
        return catalog.add_claim(self.db, code, "oe", "AB-123456", source_id=source or self.source,
                                 locator="A1", raw="Air Spring repair kit")

    def run_cli(self, *args, status=0):
        stream = StringIO()
        with redirect_stdout(stream):
            self.assertEqual(research.main(["--db", str(self.path), *args]), status)
        return json.loads(stream.getvalue())

    def test_summary_and_audit(self):
        self.assertEqual(self.run_cli("article", "sha0001")["oe"][0]["suppliers"], ["Linyi Tianyi"])
        full = self.run_cli("article", "SHA0001", "--full")
        self.assertEqual(len(full["audit_cells"]), 1)
        self.assertEqual(full["original_cross_references"][0][0]["evidence"][0]["raw"],
                         "Air Spring repair kit")

    def test_batch_keeps_order_duplicates_and_misses(self):
        path = self.path.with_suffix(".txt")
        path.write_text("missing\n\nAB123456\n", encoding="utf-8-sig")
        a, b, c = self.run_cli("oe", "ab 123456", "--file", str(path))
        self.assertEqual(a["claims"], c["claims"])
        self.assertEqual(b["claims"], [])
        self.assertEqual(a["match_codes"], ["SHA0001", "SHS0001"])

    def test_ambiguous_candidates_stay_unlinked(self):
        self.add("SHS0002")
        self.db.commit()
        data = self.run_cli("assemblies", "SHA0001")
        self.assertEqual(len(data["pairs"]), 2)
        self.assertEqual(data["unlinked"][0]["id"], self.child)
        self.assertEqual(self.db.execute("SELECT count(*) FROM assembly_pair").fetchone()[0], 0)
        self.assertEqual(self.run_cli("check"), dict(errors=[], linked=0, unlinked=1))

    def test_confirmed_route_and_missing_parent(self):
        assemblies.refresh(self.db)
        assemblies.review(self.db, "SHS0001", "SHA0001", "confirmed", ["AB123456"])
        self.db.commit()
        self.assertEqual(self.run_cli("check"), dict(errors=[], linked=1, unlinked=0))
        result, = self.run_cli("oe", "AB123456")
        self.assertEqual(result["routes"], [dict(child="SHA0001", parent="SHS0001")])
        self.assertEqual([r["gs_code"] for r in result["claims"] if r["in_gs"]], ["SHS0001"])
        workflow.decision(self.db, self.parent, "rejected", "test")
        self.db.commit()
        self.assertEqual(self.run_cli("check", status=1)["errors"][0]["issue"], "missing_parent_oe")

    def test_only_quotation_evidence_flagged(self):
        self.add("SHA0001", self.kit)
        self.db.commit()
        self.assertEqual(self.run_cli("check", status=1)["errors"],
                         [dict(issue="kit_oe_evidence", gs_code="SHA0001", id=self.child)])
        self.assertIn("SHA0001", self.run_cli("oe", "AB123456")[0]["match_codes"])
