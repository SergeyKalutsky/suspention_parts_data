from contextlib import nullcontext
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from catalog import add_source
from corporate_brands import BrandMap, import_brands


class CorporateBrandTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))

    def load(self, *names, header="Наименование"):
        rows = iter((value,) for value in (header, *names))
        with self.db, patch("corporate_brands.workbook_rows", return_value=nullcontext(("Sheet", rows))), \
                patch("corporate_brands.workbook_source", side_effect=lambda db, path, origin:
                      add_source(db, origin, path.name)):
            return import_brands(self.db)

    def test_dictionary_refresh(self):
        for _ in range(2):
            self.assertEqual(self.load("<>", None, "  ", "BMW", "BMW", "Krauf "), 2)
        self.assertEqual(dict(self.db.execute("SELECT name,locator FROM corporate_brand")),
                         {"BMW": "Sheet!A5", "Krauf": "Sheet!A7"})
        for header in ("unexpected", "Наименование"):
            with self.assertRaises(ValueError):
                self.load("<>", header=header)
        self.assertEqual(BrandMap(self.db).resolve("KRAUF", oe=False), "Krauf")
        self.load("BMW")
        self.assertIsNone(BrandMap(self.db).resolve("KRAUF", oe=False))

    def test_prefer_oe_families_only_when_available(self):
        self.load("Hyundai", "Hyundai-Kia", "Kia", "Hyundai/Kia", "VAG", "Audi",
                  "GM", "Mercedes", "Alfa/Fiat/Lancia", "Li Auto", "BMW")
        brands = BrandMap(self.db)
        for label in ("Hyundai", "KIA", "HUYNDAI", "Nuyindas", "HYUNDAI/KIA",
                      "Kia Hyundai", "HYUNDAI-KIA", "Huynday", "ＨＹＵＮＤＡＩ"):
            with self.subTest(label=label):
                self.assertEqual(brands.resolve(label, oe=True), "Hyundai-Kia")
        for source, target in [("AUDI", "VAG"), ("VW (FAW)", "VAG"), ("Mercedes-Benz", "Mercedes"),
                               ("Chevrolet", "GM"), ("FIAT", "Alfa/Fiat/Lancia"),
                               ("Li Auto (Li Xiang)", "Li Auto")]:
            self.assertEqual(brands.resolve(source, oe=True), target)
        self.assertEqual(brands.resolve("AUDI", oe=False), "Audi")
        self.assertIsNone(brands.resolve("BMW (Mercedes)", oe=True))
        self.load("Hyundai", "Kia")
        self.assertEqual(BrandMap(self.db).resolve("HYUNDAI", oe=True), "Hyundai")
        self.assertIsNone(BrandMap(self.db).resolve("Hyundai/Kia", oe=True))

    def test_spelling_and_ambiguity(self):
        self.load("Frig air", "Frigair", "AC Delco", "PnevmoPro", "Krauf", "AirBagit")
        brands = BrandMap(self.db)
        for source, target in [("FRIG air", "Frig air"), ("Frigair", "Frigair"),
                               ("ACDelco", "AC Delco"), ("Pnevmo-Pro", "PnevmoPro"),
                               (" KRAUF ", "Krauf")]:
            self.assertEqual(brands.resolve(source, oe=False), target)
        for value in ("Frig-air", "", None, "<>", "Air Auto Group", "KRAU"):
            self.assertIsNone(brands.resolve(value, oe=False))
