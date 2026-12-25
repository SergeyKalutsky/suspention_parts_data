from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import Workbook

import catalog


class YoukeyTests(unittest.TestCase):
    def test_code_lines_on_either_side_and_repeat_backfill(self):
        with TemporaryDirectory() as tmp, closing(catalog.connect(":memory:")) as db:
            catalog.initialize_schema(db)
            path = Path(tmp) / "YOUKEY Air Spring1.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.append([None, "XLB3127\nXLB3125RR", "95835801900", "Right Rear"])
            sheet.append([None, "xlb3216", "LR044852", "Front"])
            sheet.append([None, "XLB3137", "RNB000740", "Right Front"])
            sheet.append([None, "XLB3030", "123456", "Rear Left"])
            book.save(path)
            codes = {"SHA2018": {"YOUKEY": "XLB3127"},
                     "SHA2087": {"YOUKEY": "XLB3161\r\n（XLB3216）"},
                     "SHA2084": {"YOUKEY": "XLB3137\n（XLB3213）"},
                     "SHA2095": {"YOUKEY": "XLB3125"},
                     "SHA2000": {"YOUKEY": "XLB3030"}}
            for i, gs in enumerate(codes, 1):
                db.execute("INSERT INTO article VALUES (?,'Spring',?)", (gs, i))
            sid = catalog.add_source(db, "Factory order", "order")
            catalog.add_claim(db, "SHA2084", "technical", "Front Left", label="Fitting position",
                              source_id=sid, locator="Sheet!C1", raw="Front Left")
            spec = next(s for s in catalog.CATALOGS if s[0] == "Air Spring1")
            with patch.object(catalog, "ROOT", Path(tmp)), patch("builtins.print") as log:
                for partial in (True, True, False):
                    count = catalog.import_supplier(db, path, spec, codes, multiline_only=partial)
                    self.assertEqual(count, 2 if partial else 3)
                self.assertIn("SHA2084", log.call_args.args[0])
            rows = db.execute("""SELECT gs_code,value,locator FROM catalog_claim c
                                 JOIN evidence e ON c.id=e.claim_id WHERE kind='oe'""")
            self.assertCountEqual([tuple(r) for r in rows], [
                ("SHA2018", "95835801900", "Sheet!C1"),
                ("SHA2087", "LR044852", "Sheet!C2"),
                ("SHA2000", "123456", "Sheet!C4")])
            self.assertEqual(db.execute("""SELECT json_extract(qualifiers,'$.supplier_code')
                FROM claim WHERE gs_code='SHA2018' AND kind='technical'""").fetchone()[0],
                "XLB3127\nXLB3125RR")

    def test_alias_quotation_stays_audit_only(self):
        with TemporaryDirectory() as tmp, closing(catalog.connect(":memory:")) as db:
            catalog.initialize_schema(db)
            db.execute("INSERT INTO article VALUES ('SHA2087','Spring',1)")
            path = Path(tmp) / "GS repair kits Quotation 0904.XLSX"
            book = Workbook()
            book.active.append(["XLB3161", "LR044852", "Model"])
            book.save(path)
            spec = next(s for s in catalog.CATALOGS if s[0] == "repair kits")
            with patch.object(catalog, "ROOT", Path(tmp)):
                catalog.import_supplier(db, path, spec, {"SHA2087": {"YOUKEY": "XLB3161\n(XLB3216)"}},
                                        multiline_only=True)
            self.assertEqual(db.execute("SELECT locator FROM repair_kit_cell").fetchone()[0], "Sheet!B1")
            self.assertEqual(db.execute("SELECT count(*) FROM original_cross_reference").fetchone()[0], 0)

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
