from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import Workbook

import catalog


class YoukeyTests(unittest.TestCase):
    def test_only_vertical_data_cells_propagate(self):
        ranges = [(0, 3, 1, 2), (0, 2, 2, 3), (0, 2, 3, 5), (0, 2, 5, 6)]
        self.assertEqual(catalog.inherited_cells(ranges, lambda r, c: "LR041777"),
                         {(1, 2): ("LR041777", "C1:C2")})

    def test_shared_fields_keep_review_and_row_configuration(self):
        with TemporaryDirectory() as tmp, closing(catalog.connect(":memory:")) as db:
            catalog.initialize_schema(db)
            path = Path(tmp) / "YOUKEY Valve Block.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.append([None, "A", "LR041777", "first", "Velar"])
            sheet.append([None, "B", None, "second"])
            sheet.append([None, "B", None, "second"])
            sheet.merge_cells("C1:C2")
            sheet.merge_cells("E1:E2")
            book.save(path)
            db.execute("INSERT INTO article VALUES ('AVB0001','Valve',1)")
            sid = catalog.add_source(db, "Linyi Tianyi", "original")
            cid = catalog.add_claim(db, "AVB0001", "oe", "LR041777", label="LAND ROVER",
                                    source_id=sid, locator="Sheet!J1", raw="LR041777")
            db.execute("INSERT INTO review(claim_id,status,reviewer,note) VALUES (?,'confirmed','test','ok')", (cid,))
            spec = next(s for s in catalog.CATALOGS if s[0] == "Valve Block")
            codes = {"AVB0001": {"YOUKEY": "B"}}
            with patch.object(catalog, "ROOT", Path(tmp)):
                for partial in (True, True, False):
                    catalog.import_supplier(db, path, spec, codes, merged_only=partial)
            rows = db.execute("SELECT id,status FROM catalog_claim WHERE kind='oe'").fetchall()
            self.assertEqual([tuple(r) for r in rows], [(cid, "confirmed")])
            self.assertCountEqual([r[0] for r in db.execute("SELECT locator FROM evidence")],
                                  ["Sheet!J1", "Sheet!C1:C2", "Sheet!E1:E2", "Sheet!D2", "Sheet!D3"])
