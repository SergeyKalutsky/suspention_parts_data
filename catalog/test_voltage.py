import sqlite3
import unittest
from pathlib import Path

from catalog import add_claim, add_source
from matching import initialize, offers
from voltage import listing_source


class VoltageTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        self.db.execute("INSERT INTO article VALUES ('AVB0009','Valve blocks',1)")
        initialize(self.db)

    def test_audit_supersedes_stale_csv_filename(self):
        row = dict(voltage_article="WDH1014", source_file="WDK1024.html", source_url="wrong")
        with self.assertRaises(ValueError):
            listing_source(self.db, row, {}, {})
        page = dict(source_file=r"pages\wdh1014.html", source_url="correct")
        listing_source(self.db, row, {"wdh1014": page}, {})
        self.assertEqual(row["source_file"], page["source_file"])
        self.assertEqual(row["source_url"], page["source_url"])

    def test_shared_source_does_not_mix_listing_oes(self):
        sid = add_source(self.db, "Voltage catalog", "WDK1024.html")
        for article, number in (("WDH1014", "558103M000"), ("WDK1024", "558202J000")):
            add_claim(self.db, "AVB0009", "oe", number, label="Hyundai", source_id=sid,
                      locator=number, raw={"voltage_article": article})
        add_claim(self.db, "AVB0009", "aftermarket", "WDK1024GG", label="KRAUF",
                  source_id=sid, locator="cross", raw={"voltage_article": "WDK1024"})
        offer, = offers(self.db)
        self.assertEqual(offer[5]["oe_numbers"], {"Hyundai": ["558202J000"]})
